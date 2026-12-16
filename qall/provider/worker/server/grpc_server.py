# Copyright 2026 Scaleway
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import signal
import threading
import grpc

from concurrent import futures

from qio.core import QuantumProgram, QuantumProgramResult, QuantumComputationParameters

from google.protobuf.json_format import MessageToDict, ParseDict

from ..protobuf.qc_worker_api_v1 import (
    qc_worker_api_v1_pb2 as pb2,
)
from ..protobuf.qc_worker_api_v1 import (
    qc_worker_api_v1_pb2_grpc as pb2_grpc,
)

from qall.interop.mapping import (
    qio_program_to_native_program,
    native_result_to_qio_result,
)
from qall.provider.login import get_credentials_from_env

from ..context import QuantumContext
from .qc_worker import QuantumWorker


def context_from_proto(
    proto: pb2.QuantumContext,
) -> QuantumContext:
    config = (
        MessageToDict(proto.configuration) if proto.HasField("configuration") else {}
    )
    meta = MessageToDict(proto.metadata) if proto.HasField("metadata") else {}

    return QuantumContext(
        resource=proto.resource,
        configuration=config,
        metadata=meta,
        bin_metadata=dict(proto.bin_metadata),
    )


def context_to_proto(
    context: QuantumContext,
) -> pb2.QuantumContext:
    pb_context = pb2.QuantumContext(
        resource=context.resource or "",
    )

    if context.configuration:
        ParseDict(context.configuration, pb_context.configuration)

    if context.metadata:
        ParseDict(context.metadata, pb_context.metadata)

    if context.bin_metadata:
        pb_context.bin_metadata.update(context.bin_metadata)

    return pb_context


class QuantumWorkerApi(pb2_grpc.ApiServicer):
    def __init__(
        self,
        worker: QuantumWorker,
    ) -> None:
        self.__worker = worker
        self.__active_context: QuantumContext | None = None
        self.__context_lock = threading.Lock()

    def _cleanup_active_context(self) -> None:
        with self.__context_lock:
            ctx = self.__active_context
            self.__active_context = None

        if ctx is not None:
            try:
                print("[WorkerExecutor] Cleaning up active context on shutdown")
                self.__worker.close_context(ctx)
            except Exception as exc:
                print(f"[WorkerExecutor] Error while closing active context: {exc}")

    def CreateContext(
        self,
        request: pb2.CreateContextRequest,
        grpc_context: grpc.ServicerContext,
    ) -> pb2.QuantumContext:

        print("received create context")

        try:
            creds = get_credentials_from_env()
            resource = creds.pop("target_resource", None)

            context = QuantumContext(
                configuration=dict(request.configuration),
                metadata=dict(request.metadata),
                bin_metadata=None,
            )

            context = self.__worker.create_context(
                resource=resource, context=context, **creds
            )

            with self.__context_lock:
                self.__active_context = context

            return context_to_proto(context)

        except Exception as exc:
            print("exception occured in worker.create_context", exc)

            grpc_context.abort(
                grpc.StatusCode.INTERNAL,
                str(exc),
            )

    def Sample(
        self,
        request: pb2.SampleRequest,
        grpc_context: grpc.ServicerContext,
    ) -> pb2.SampleResponse:

        print("received run")

        try:
            context = context_from_proto(request.context)

            with self.__context_lock:
                self.__active_context = context

            program = self._deserialize_program(request.program)

            params = self._deserialize_params(request.parameters)

            native_program = qio_program_to_native_program(
                program, self.__worker.capabilities.input_format
            )

            result = self.__worker.sample(
                program=native_program,
                shots=params.shots,
                context=context,
                **params.options,
            )

            print("result from worker.run", type(result), result)

            qio_result = native_result_to_qio_result(result)

            return pb2.SampleResponse(
                result=self._serialize_result(qio_result),
                context=context_to_proto(context),
            )
        except Exception as exc:
            print("exception occured in worker.run", exc)

            return pb2.SampleResponse(
                error=pb2.Error(
                    code=pb2.Error.EXECUTION_FAILED,
                    message=str(exc),
                )
            )

    def Estimate(
        self,
        request: pb2.EstimateRequest,
        grpc_context: grpc.ServicerContext,
    ) -> pb2.EstimateResponse:
        return pb2.EstimateResponse(
            error=pb2.Error(
                code=pb2.Error.EXECUTION_FAILED,
                message="not implemented",
            )
        )

    def CloseContext(
        self,
        request: pb2.CloseContextRequest,
        grpc_context: grpc.ServicerContext,
    ) -> pb2.QuantumContext:

        print("received close context")

        try:
            context = context_from_proto(request.context)

            context = self.__worker.close_context(context)

            with self.__context_lock:
                self.__active_context = context

            return context_to_proto(context)

        except Exception as exc:
            print("exception occured in worker.close_context", exc)
            grpc_context.abort(
                grpc.StatusCode.INTERNAL,
                str(exc),
            )

    def GetCapabilities(
        self,
        request: pb2.GetCapabilitiesRequest,
        grpc_context: grpc.ServicerContext,
    ) -> pb2.Capabilities:

        c = self.__worker.capabilities

        return pb2.Capabilities(input_format=c.input_format)

    def _deserialize_program(
        self,
        proto: pb2.QuantumProgram,
    ) -> QuantumProgram:
        if proto.format == "qio":
            return QuantumProgram.from_json_str(proto.payload.decode("utf-8"))
        raise NotImplementedError

    def _deserialize_params(
        self,
        proto: pb2.QuantumProgramParameters,
    ) -> dict:
        if proto.format == "qio":
            return QuantumComputationParameters.from_json_str(
                proto.payload.decode("utf-8")
            )
        raise NotImplementedError

    def _serialize_result(
        self,
        result: QuantumProgramResult,
    ) -> pb2.QuantumProgramResult:

        return pb2.QuantumProgramResult(
            format="qio",
            version="1",
            payload=result.to_json_str().encode("utf-8"),
        )

    def serve(
        self,
        port: str | int,
        host: str = "0.0.0.0",
    ) -> grpc.Server:
        server = grpc.server(
            futures.ThreadPoolExecutor(max_workers=10),
        )
        pb2_grpc.add_ApiServicer_to_server(
            self,
            server,
        )

        address = f"{host}:{port}"
        server.add_insecure_port(address)

        def _handle_shutdown(signum, frame):
            print(f"[WorkerExecutor] Received signal {signum}, shutting down...")
            server.stop(grace=5)

        signal.signal(signal.SIGTERM, _handle_shutdown)
        signal.signal(signal.SIGINT, _handle_shutdown)

        print(f"[WorkerExecutor] Starting gRPC server on {address}")
        server.start()

        try:
            server.wait_for_termination()
        finally:
            print("[WorkerExecutor] Stopping gRPC server")
            self._cleanup_active_context()
            server.stop(grace=5)

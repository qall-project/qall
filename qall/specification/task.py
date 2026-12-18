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
from __future__ import annotations

import ast
import base64
import builtins
import importlib
import importlib.metadata
import sys
import sysconfig
import types
import cloudpickle
import inspect
import textwrap
import importlib.util
import site
import sys

from collections.abc import Iterable
from dataclasses import dataclass, field
from dataclasses_json import config, dataclass_json
from pathlib import Path
from typing import Literal, Callable, Any, ClassVar, Optional, Union

from .imports import (
    discover_file_global_imports,
    external_import_module_names,
    lenient_imports,
    map_imports_to_packages,
    merge_requirements,
    _STDLIB_NAMES,
)

from .run_analyzer import extract_runs


def __getattr__(name: str):
    # ``extract_samples`` lives in ``quantum_analyzer`` (which pulls qio/numpy).
    # Resolve it on demand so importing the specification DTOs does not import
    # the quantum stack.
    if name == "extract_samples":
        from .quantum_analyzer import extract_samples

        globals()[name] = extract_samples
        return extract_samples
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@dataclass_json
@dataclass
class TaskSpec:
    func: Optional[Callable] = field(
        default=None, metadata=config(exclude=lambda _: True)
    )

    # Decorator arguments
    entrypoint: bool = field(default=False)
    pure: bool = field(default=True)
    retry: Optional[int] = None
    image: str = field(default="python:3.13")
    requirements: list[str] = field(default_factory=list)
    imports: dict[str, list[str]] = field(default_factory=dict)
    local_dependencies: dict[str, str] = field(default_factory=dict)
    quantum_resources: dict[str, Any] = field(default_factory=dict)
    classical_resources: dict[str, Any] = field(default_factory=dict)

    name: Optional[str] = None
    source: Optional[str] = None
    quantum_runs: list[dict[str, Any]] = field(default_factory=list)
    external_runs: list[str] = field(default_factory=list)
    # Names of dataloaders (see `qall dataloader add`) bound as virtual
    # POSIX mount points when the task executes.
    dataloaders: list[str] = field(default_factory=list)

    # Qall SDK version this task was compiled with; stamped into the payload's
    # `runtime.qall_version` (required by the daemon to resolve task payloads).
    runtime_qall_version: str = field(default="")

    # Class variables for workflow state management
    _mode: ClassVar[Literal["COMPILATION", "EXECUTION"]] = "EXECUTION"
    _parent_workflow: ClassVar[Any] = None
    # Pip package names mapped from the workflow file's *global* (module-body
    # scope) third-party imports; merged into each task's piprequirements at
    # creation time. Imports made inside task bodies (task-scope) are the
    # user's per-task piprequirements responsibility.
    _discovered_requirements: ClassVar[Optional[set[str]]] = None

    def __post_init__(self):
        # Standard instanciation via decorator
        if self.func is not None:
            self.name = self.func.__name__
            self.source = _remove_task_decorator(
                textwrap.dedent(inspect.getsource(self.func)),
                _task_decorator_names(self.func),
            )
            self.imports = _extract_imports_from_function(self.func)
            synthesized: set[str] = set()
            self.local_dependencies = _bundle_local_dependencies(
                self.func,
                bound_sources=import_bound_sources(
                    self.imports.get("external_imports", [])
                ),
                synthesized=synthesized,
            )
            merge_synthesized_imports(self.imports, synthesized)

            from .quantum_analyzer import extract_samples

            self.quantum_runs = extract_samples(
                self.func,
                self.source,
                self.local_dependencies,
                self.imports,
            )
            self.external_runs = extract_runs(
                self.func,
                self.source,
                self.local_dependencies,
            )

            # Auto-populate requirements with the third-party packages
            # discovered for the workflow being compiled (if any).
            # if TaskSpec._discovered_requirements:
            #     self.requirements = merge_requirements(
            #         self.requirements, TaskSpec._discovered_requirements
            #     )
            src_file = inspect.getsourcefile(self.func)
            global_modules = (
                discover_file_global_imports(src_file)
                if src_file and Path(src_file).exists()
                else set()
            )
            used_modules = external_import_module_names(
                self.imports.get("external_imports", [])
            )
            discovered_for_task = {
                name
                for name in (global_modules & used_modules)
                if name not in _STDLIB_NAMES and name != "qall"
            }

            if discovered_for_task:
                self.requirements = merge_requirements(
                    self.requirements,
                    map_imports_to_packages(discovered_for_task),
                )

        # Deserialized from JSON
        else:
            self.func = self._infer_func_from_state()

        self.runtime_qall_version = importlib.metadata.version("qall")

        # Workflow state management (Runs in both modes)
        if TaskSpec._parent_workflow is not None:
            TaskSpec._parent_workflow.declare_task(self)

            if self.entrypoint:
                TaskSpec._parent_workflow.entrypoint_task = self

        # Track every TaskSpec by name so standalone reconstructions can
        # resolve cross-task references that have no parent workflow.
        _TASK_REGISTRY[self.name] = self

    def __call__(self, *args, **kwargs):
        if TaskSpec._mode == "COMPILATION":
            return self
        elif TaskSpec._mode == "EXECUTION":
            return self.func(*args, **kwargs)
        else:
            raise RuntimeError(
                f"Task {self.name} is in invalid state: {TaskSpec._mode}"
            )

    @classmethod
    def compilation(cls, workflow_ctx: Optional[Any] = None):
        cls._mode = "COMPILATION"
        if workflow_ctx is not None:
            cls._parent_workflow = workflow_ctx

    @classmethod
    def execution(cls):
        cls._mode = "EXECUTION"

    @classmethod
    def reset(cls):
        cls._mode = "EXECUTION"
        cls._parent_workflow = None
        cls._discovered_requirements = None
        _TASK_REGISTRY.clear()

    def _infer_func_from_state(self) -> Callable:
        """
        Reconstructs the Callable using self.name or self.source.

        The function is recreated inside a fresh, self-contained namespace
        (only builtins plus the serialization helpers are pre-seeded). Once the
        source has been executed, any global name still missing that refers to
        another known qall task is resolved lazily:

        - inside a WorkflowSpec, references are injected from the workflow's own
          task registry after every task has been reconstructed
          (see WorkflowSpec._resolve_cross_task_references);
        - for a standalone TaskSpec, references fall back to the process-wide
          task registry (_TASK_REGISTRY).
        """
        task_globals = _new_reconstruction_namespace()

        # Missing third-party packages (statically captured when the task was
        # compiled) are stubbed so deserialization never crashes on imports for
        # packages that are not installed in this environment.
        stub_set = external_import_module_names(
            self.imports.get("external_imports", [])
        )

        with lenient_imports(stub_set):
            # Add global imports of the task's source code
            for import_stmt in self.imports.get("external_imports", []):
                exec(import_stmt, task_globals)

            # Local imports are best-effort: when the local module is importable in
            # the target environment it provides the real objects; otherwise the
            # bundled local dependencies (and task registry) already carry them.
            for import_stmt in self.imports.get("local_imports", []):
                try:
                    exec(import_stmt, task_globals)
                except Exception:
                    pass

            # Inject local dependencies (variables, helper functions, classes)
            if hasattr(self, "local_dependencies") and self.local_dependencies:
                for dep_name, dep_source in self.local_dependencies.items():
                    _exec_local_dependency(dep_name, dep_source, task_globals)

            # Execute the main function source (defines itself)
            exec(self.source, task_globals)

        # Retrieve and returns the reconstructed function
        if self.name not in task_globals:
            raise RuntimeError(
                f"Failed to reconstruct task function {self.name!r}: "
                "the re-executed source did not define it."
            )
        func = task_globals[self.name]

        # Standalone tasks have no parent workflow to resolve cross-task
        # references from, so fall back to the process-wide task registry.
        if TaskSpec._parent_workflow is None:
            _inject_referenced_tasks(task_globals, _TASK_REGISTRY)

        return func

    def to_file(self, filepath: Union[Path, str]) -> None:
        """Serializes the Task and saves it to a JSON file."""
        path = Path(filepath)
        json_str = self.to_json(indent=4)
        path.write_text(json_str, encoding="utf-8")

    @classmethod
    def from_file(cls, filepath: Union[Path, str]) -> "TaskSpec":
        """Reads a JSON file and deserializes it into a Task instance."""
        path = Path(filepath)
        if not path.exists():
            raise FileNotFoundError(f"Cannot load Task. File not found: {path}")
        json_str = path.read_text(encoding="utf-8")
        return cls.from_json(json_str)

    def to_bytes(self) -> bytes:
        """Serializes the Task to bytes."""
        return cloudpickle.dumps(self)

    @classmethod
    def from_bytes(cls, data: bytes) -> "TaskSpec":
        """Deserializes bytes into a Task instance."""
        return cloudpickle.loads(data)

    def __eq__(self, rhs: "TaskSpec") -> bool:
        for attr in [
            "name",
            "entrypoint",
            "source",
            "requirements",
            "quantum_runs",
            "external_runs",
            "dataloaders",
        ]:
            if getattr(self, attr) != getattr(rhs, attr):
                return False
        return True


### DECORATORS ###


DECORATORS = ("@task", "@workflow")

# Process-wide registry of every TaskSpec created, keyed by task name. Used to
# resolve cross-task references for standalone TaskSpec reconstructions that
# have no parent workflow to pull references from.
_TASK_REGISTRY: dict[str, "TaskSpec"] = {}


### HELPERS ###


def _new_reconstruction_namespace() -> dict:
    """Fresh execution namespace used to rebuild a task/worker from source."""
    return {
        "__builtins__": builtins,
        "cloudpickle": cloudpickle,
        "base64": base64,
    }


def _decorator_head(dec: ast.AST) -> Optional[str]:
    """
    Returns the "head" of a decorator expression (the function/name being
    invoked) as a string, e.g.:

        @task()           -> "task"
        @qall.task()     -> "qall.task"
        @qtask            -> "qtask"
        @foo.bar(1, x=2)  -> "foo.bar"
    """
    while isinstance(dec, ast.Call):
        dec = dec.func
    if isinstance(dec, ast.Name):
        return dec.id
    if isinstance(dec, ast.Attribute):
        return ast.unparse(dec)
    return None


def _is_qall_decorator(dec_node: ast.AST) -> bool:
    if isinstance(dec_node, ast.Call):
        dec_node = dec_node.func
    if isinstance(dec_node, ast.Name):
        return dec_node.id in ("task", "workflow")
    if isinstance(dec_node, ast.Attribute):
        return dec_node.attr in ("task", "workflow")
    return False


def _task_decorator_names(func: Callable) -> set[str]:
    """
    Detects the local names (including aliases such as `qtask`) that actually
    refer to a qall task decorator inside the function's defining module.
    """
    names = {"task", "workflow"}
    try:
        for name, value in func.__globals__.items():
            if getattr(value, "__module__", None) == "qall.sdk.decorator" and getattr(
                value, "__name__", None
            ) in ("task", "workflow"):
                names.add(name)
    except Exception:
        pass
    return names


def _remove_task_decorator(
    source_code: str, decorator_names: Optional[set[str]] = None
) -> str:
    """
    Parses Python source code and removes qall task/workflow decorators,
    handling plain (`@task`), called (`@task(...)`), qualified (`@qall.task()`)
    and aliased (`@qtask()`) forms while keeping foreign decorators untouched.
    """
    if decorator_names is None:
        decorator_names = {"task", "workflow"}

    tree = ast.parse(source_code)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            cleaned_decorators = []
            for dec in node.decorator_list:
                head = _decorator_head(dec)
                if head in decorator_names:
                    continue
                if head is not None and (
                    head.endswith(".task") or head.endswith(".workflow")
                ):
                    continue
                cleaned_decorators.append(dec)
            node.decorator_list = cleaned_decorators

            cleaned_decorators = [
                dec for dec in node.decorator_list if not _is_qall_decorator(dec)
            ]

    return ast.unparse(tree)


# Dynamically resolve the system's library paths to detect pip and stdlib packages
_STDLIB_PATH = Path(sysconfig.get_path("stdlib")).resolve()
_PURELIB_PATH = Path(sysconfig.get_path("purelib")).resolve()
_PLATLIB_PATH = Path(sysconfig.get_path("platlib")).resolve()


def _is_tl_import(module_name: str) -> bool:
    """True if the import belongs to the qall task library itself."""
    if not module_name:
        return False
    return module_name == "qall" or module_name.startswith("qall.")


def _is_local_import(module_name: str, level: int) -> bool:
    """
    Determines if a module is local/user-based vs external (pip/stdlib).
    """
    # Relative imports (e.g., 'from .utils import X') are inherently local
    if level > 0:
        return True

    if not module_name:
        return False

    base_module = module_name.split(".")[0]

    # Check Python standard library built-in module names
    # if base_module in sys.stdlib_module_names:
    if base_module in sys.builtin_module_names:
        return False

    try:
        spec = importlib.util.find_spec(base_module)
    except Exception:
        return False

    # Standard built-ins (like 'sys' or 'math') or unresolvable specs
    origin = getattr(spec, "origin", None)
    if spec is None or origin in ("built-in", "frozen"):
        return False

    paths_to_check = []
    if origin:
        # Standard module with an __init__.py or specific file
        paths_to_check.append(Path(origin).resolve())
    elif spec.submodule_search_locations:
        paths_to_check.extend(
            [Path(p).resolve() for p in spec.submodule_search_locations]
        )
    else:
        return False

    # Retrieve all external site-packages directories
    site_paths = set()
    try:
        for p in site.getsitepackages():
            site_paths.add(Path(p).resolve())
    except Exception:
        pass
    try:
        site_paths.add(Path(site.getusersitepackages()).resolve())
    except Exception:
        pass

    for p in paths_to_check:
        p_str = str(p)

        # A. Check if the path lives in site-packages or dist-packages
        if "site-packages" in p_str or "dist-packages" in p_str:
            return False

        # B. Check relative to resolved site-packages paths
        for sp in site_paths:
            if p.is_relative_to(sp):
                return False

        # C. Check standard sysconfig paths (purelib / platlib / stdlib)
        if (
            p.is_relative_to(_PURELIB_PATH)
            or p.is_relative_to(_PLATLIB_PATH)
            or p.is_relative_to(_STDLIB_PATH)
        ):
            return False

    # If the module is not in any external package directory, treat as local
    return True


def _path_is_external(p: Path) -> bool:
    parts = set(p.parts)
    if "site-packages" in parts or "dist-packages" in parts:
        return True

    user_site = Path(site.getusersitepackages()).resolve()

    if p.is_relative_to(user_site):
        return True

    for std_path in (_PURELIB_PATH, _PLATLIB_PATH, _STDLIB_PATH):
        try:
            if p.is_relative_to(std_path):
                return True
        except (ValueError, RuntimeError):
            continue

    return False


def _module_is_local(module_obj: types.ModuleType) -> bool:
    """
    Path-based locality check for an already-loaded module object. More reliable
    than a late find_spec() because it does not depend on the module being
    resolvable from the current sys.path.
    """
    file = getattr(module_obj, "__file__", None)
    if file:
        return not _path_is_external(Path(file).resolve())

    search_paths = getattr(module_obj, "__path__", None)

    if search_paths:
        for sp in search_paths:
            if _path_is_external(Path(sp).resolve()):
                return False
        return True
    return False


def _object_is_local(obj: Any) -> bool:
    """
    Determines whether an object is user-defined (local) rather than part of an
    installed package or the standard library, based on where it is defined.
    """
    try:
        source_file = inspect.getsourcefile(obj)
    except TypeError:
        source_file = None

    if source_file:
        return not _path_is_external(Path(source_file).resolve())

    module_name = getattr(obj, "__module__", None)
    if module_name:
        module_obj = sys.modules.get(module_name)
        if module_obj is not None:
            return _module_is_local(module_obj)
    return not module_name or module_name.split(".")[0] not in sys.builtin_module_names


def _collect_annotation_names(expr: ast.AST, names: set[str]) -> None:
    """Collects every ``Name`` referenced by an annotation/default expression."""
    # Literal string annotations (e.g. `def f(x: "Path")`) are parsed so their
    # referenced names are still captured.
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        try:
            expr = ast.parse(expr.value, mode="eval")
        except (SyntaxError, ValueError):
            return
    for sub in ast.walk(expr):
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
            names.add(sub.id)


def _signature_referenced_names(tree: ast.AST) -> set[str]:
    """
    Names referenced by a function's *signature*: parameter annotations, return
    annotation, default values and type parameters.

    These expressions are evaluated at definition time in the enclosing module
    scope, so ``inspect.getclosurevars`` (which only reports the function
    body's globals/nonlocals) does not see them. Without them, imports used
    solely for a task's prototype -- e.g. ``def f(path: Path)`` -- are dropped
    from ``external_imports`` and never shipped to the worker runtime.
    """
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        args = node.args
        for arg in [
            *args.posonlyargs,
            *args.args,
            *args.kwonlyargs,
            args.vararg,
            args.kwarg,
        ]:
            if arg is None:
                continue
            if arg.annotation is not None:
                _collect_annotation_names(arg.annotation, names)

        for default in args.defaults:
            _collect_annotation_names(default, names)
        for default in args.kw_defaults:
            if default is not None:
                _collect_annotation_names(default, names)

        if node.returns is not None:
            _collect_annotation_names(node.returns, names)

        for type_param in getattr(node, "type_params", ()):
            bound = getattr(type_param, "bound", None)
            if bound is not None:
                _collect_annotation_names(bound, names)
            default_value = getattr(type_param, "default_value", None)
            if default_value is not None:
                _collect_annotation_names(default_value, names)

    return names


def _extract_imports_from_function(func: Callable) -> dict[str, list[str]]:
    """
    Extract import statements required by a function, filtering for actual usage,
    and sorting them into external (pip/stdlib) and local categories.
    """
    try:
        func_source = textwrap.dedent(inspect.getsource(func))
        func_tree = ast.parse(func_source)
        source_file = inspect.getsourcefile(func)
        if not source_file:
            return {"external_imports": [], "local_imports": []}
        func_file = Path(source_file)
    except (TypeError, OSError, SyntaxError):
        return {"external_imports": [], "local_imports": []}

    # Names the function actually references at module level (globals/nonlocals).
    # Using getclosurevars avoids the false positives that come from scanning the
    # whole file for every AST-loaded name (decorators, locals, unrelated funcs).
    referenced: set[str] = set()
    try:
        closure_vars = inspect.getclosurevars(func)
        referenced.update(closure_vars.globals.keys())
        referenced.update(closure_vars.nonlocals.keys())
    except TypeError:
        # Built-ins / unsupported callables: fall back to AST-level name loading.
        referenced.update(
            node.id
            for node in ast.walk(func_tree)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        )

    # Names bound by imports inside the function body are also referenced names.
    for node in ast.walk(func_tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.asname:
                    referenced.add(alias.asname)
                elif isinstance(node, ast.Import):
                    referenced.add(alias.name.split(".")[0])
                else:
                    referenced.add(alias.name)

    # Signature expressions (annotations + defaults) are def-time expressions
    # evaluated in the enclosing module scope, invisible to getclosurevars; add
    # their names so prototype-only imports are captured and shipped to the
    # worker runtime alongside the ones used by the body.
    referenced.update(_signature_referenced_names(func_tree))

    local_imports: set[str] = set()
    external_imports: set[str] = set()

    try:
        source_file = inspect.getsourcefile(func)
    except TypeError:
        source_file = None
    if source_file is None:
        return {"external_imports": [], "local_imports": []}

    func_file = Path(source_file)
    if not func_file.exists():
        return {"external_imports": [], "local_imports": []}

    with open(func_file, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read())

    func_globals = getattr(func, "__globals__", {})

    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue

        bound_names: set[str] = set()
        star_import = False
        for alias in node.names:
            if alias.name == "*":
                star_import = True
                continue
            if alias.asname:
                bound_names.add(alias.asname)
            elif isinstance(node, ast.Import):
                bound_names.add(alias.name.split(".")[0])
            else:
                bound_names.add(alias.name)

        if star_import:
            if not referenced:
                continue
        elif not bound_names.intersection(referenced):
            continue

        level = getattr(node, "level", 0)
        if isinstance(node, ast.ImportFrom):
            module_name = node.module or ""
        else:
            module_name = node.names[0].name

        # Never transport the task library itself.
        if _is_tl_import(module_name):
            continue

        # Prefer object-based locality when the bound object is an available module.
        is_local = None
        if not star_import:
            for bound in bound_names:
                bound_obj = func_globals.get(bound)
                if isinstance(bound_obj, types.ModuleType):
                    is_local = _module_is_local(bound_obj)
                    break
        if is_local is None:
            is_local = _is_local_import(module_name, level)

        import_str = ast.unparse(node)
        if is_local:
            local_imports.add(import_str)
        else:
            external_imports.add(import_str)

    return {
        "external_imports": sorted(external_imports),
        "local_imports": sorted(local_imports),
    }


def _serialize_value(name: str, obj: Any) -> str:
    """
    Serializes an arbitrary global value into executable Python source.

    Plain primitives and containers are emitted via repr() (validated with
    ast.literal_eval for round-trip safety); anything else is transported
    through cloudpickle + base64.
    """
    try:
        literal = ast.literal_eval(repr(obj))
        if type(literal) is type(obj) or isinstance(
            obj,
            (
                str,
                bytes,
                int,
                float,
                complex,
                bool,
                type(None),
                list,
                tuple,
                dict,
                set,
                frozenset,
            ),
        ):
            return f"{name} = {obj!r}"
    except Exception:
        pass

    payload = base64.b64encode(cloudpickle.dumps(obj)).decode("ascii")
    return f"import base64\n{name} = cloudpickle.loads(base64.b64decode({payload!r}))"


def import_bound_sources(external_imports: Iterable[str]) -> dict[str, tuple[str, str]]:
    """
    Maps each name bound by a set of external import statements to the
    ``(module, attribute)`` pair it loads from, e.g.::

        "from math import exp"          -> {"exp": ("math", "exp")}
        "from math import exp as e"     -> {"e": ("math", "exp")}

    ``from ... import *`` statements add no entry (a wildcard cannot be
    identity-checked), and ``import x`` / ``import x as y`` statements are
    ignored: the names they bind are module objects, which the bundler never
    serializes. Used to detect task/workflow globals that a shipped import
    already re-provides as the *same* object.
    """
    bound: dict[str, tuple[str, str]] = {}
    for statement in external_imports:
        try:
            tree = ast.parse(statement)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if node.level > 0 or not node.module:
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                bound[alias.asname or alias.name] = (node.module, alias.name)
    return bound


def _object_is_reexported_by_import(
    name: str,
    obj: Any,
    bound_sources: Optional[dict[str, tuple[str, str]]] = None,
) -> bool:
    """
    True if a shipped external import statement binds ``name`` to *exactly*
    ``obj`` (identity), i.e. executing that import in the target runtime
    already yields this same object, making a serialized copy redundant.

    Only top-level attribute loads (``from M import X[ as name]``) are
    considered. If the module cannot be imported from the current environment
    the check returns False and the caller keeps bundling as before.
    """
    if not bound_sources:
        return False
    source = bound_sources.get(name)
    if source is None:
        return False
    module_name, attr = source
    try:
        module = importlib.import_module(module_name)
        value = getattr(module, attr)
    except Exception:
        return False
    return value is obj


def _object_import_source(name: str, obj: Any) -> Optional[tuple[str, str]]:
    """
    If ``obj`` is the *exact* attribute ``name`` of an importable **external**
    module (e.g. ``math.exp`` bound as the module global ``exp``), return
    ``(module, name)`` so a ``from module import name`` statement can re-provide
    it in the target runtime.

    Returns None when the object cannot be re-imported that way: no ``__module__``,
    the qall task library, local (user) modules, packages not installed in this
    environment, or when ``name`` does not resolve back to ``obj`` (aliases,
    shadowed names).
    """
    module_name = getattr(obj, "__module__", None)
    if not module_name or _is_tl_import(module_name):
        return None
    try:
        module = importlib.import_module(module_name)
    except Exception:
        return None
    if _module_is_local(module):
        # A local module cannot be imported in the target runtime.
        return None
    try:
        value = getattr(module, name)
    except AttributeError:
        return None
    return (module_name, name) if value is obj else None


def merge_synthesized_imports(
    imports: dict[str, list[str]], synthesized: Iterable[str]
) -> None:
    """
    Merges import statements synthesized during dependency bundling (see
    ``_bundle_object``) into a task/worker's ``imports`` so the payload
    assembly and JSON round-trip both ship them. Deduplicated and kept sorted.
    """
    if not synthesized:
        return
    existing = imports.setdefault("external_imports", [])
    for statement in sorted(synthesized):
        if statement not in existing:
            existing.append(statement)
    existing.sort()


def _is_definition_source(source: str) -> bool:
    stripped = source.lstrip()
    return stripped.startswith(("def ", "class ", "async def "))


def _reorder_dependencies(bundled: dict[str, str]) -> dict[str, str]:
    """
    Plain value assignments are self-contained (repr or cloudpickle) and must be
    executed before function/class definitions that may reference them (default
    arguments, class-level constants, ...).
    """
    assignments = {k: v for k, v in bundled.items() if not _is_definition_source(v)}
    definitions = {k: v for k, v in bundled.items() if _is_definition_source(v)}
    return {**assignments, **definitions}


def _find_attribute_chains(tree: ast.AST, root_name: str) -> list[tuple[str, ...]]:
    """Finds `root.a.b...` attribute chains referenced inside an AST."""
    chains: set[tuple[str, ...]] = set()

    class _Visitor(ast.NodeVisitor):
        def visit_Attribute(self, node):
            parts = []
            current = node
            while isinstance(current, ast.Attribute):
                parts.append(current.attr)
                current = current.value
            if isinstance(current, ast.Name) and current.id == root_name:
                parts.reverse()
                chains.add(tuple(parts))
            self.generic_visit(node)

    _Visitor().visit(tree)
    return sorted(chains, key=len)


def _bundle_object(
    name: str,
    obj: Any,
    bundled: dict[str, str],
    visited: set,
    bound_sources: Optional[dict[str, tuple[str, str]]] = None,
    synthesized: Optional[set[str]] = None,
) -> None:
    """Bundles a single dependency object (function/class/value) into source."""
    if synthesized is None:
        synthesized = set()
    obj_id = id(obj)
    if obj_id in visited:
        return
    visited.add(obj_id)

    # Modules are transported through the import statements in `imports`.
    if isinstance(obj, types.ModuleType):
        return

    # Sub-tasks are resolved at reconstruction time (registry / workflow tasks).
    if isinstance(obj, TaskSpec):
        return

    # Never bundle the qall task library itself. Qall SDK callables (task,
    # workflow, run, execute_quantum_sample, ...) are always available in the
    # target runtime, and shipping their bare function source - without the
    # module-level imports their signatures rely on (e.g. `from typing import
    # Optional`) - produces payloads that crash with NameError. This is the
    # per-object guard backing _bundle_module_members, using the same
    # _is_tl_import filter that already keeps `import qall.*` out of the
    # transported imports. It covers direct name references too, such as
    # `from qall import run` used inside a task body.
    if isinstance(obj, (types.FunctionType, type)) and _is_tl_import(
        getattr(obj, "__module__", "") or ""
    ):
        return

    if isinstance(obj, (types.FunctionType, type)):
        # External (pip / stdlib) functions and classes are not re-bundled as
        # source -- the import statements already make them available.
        if not _object_is_local(obj):
            return

        try:
            source = textwrap.dedent(inspect.getsource(obj))
        except (TypeError, OSError):
            bundled[name] = _serialize_value(name, obj)
            return
        bundled[name] = source

        if isinstance(obj, types.FunctionType):
            nested = _bundle_local_dependencies(
                obj, visited, bound_sources, synthesized
            )
        else:
            nested = {}
            for _, method in inspect.getmembers(obj, predicate=inspect.isfunction):
                nested.update(
                    _bundle_local_dependencies(
                        method, visited, bound_sources, synthesized
                    )
                )
        for dep_name, dep_source in nested.items():
            bundled.setdefault(dep_name, dep_source)
    else:
        # Plain values (Path, datetime, containers of objects, lambdas,
        # partials, ...) are always transported: their serialization does not
        # depend on where their defining class lives. Two exceptions where the
        # object is already re-producible in the target runtime without
        # serialization:
        #  - a value that a shipped external import re-produces as the *same*
        #    object (e.g. a stdlib callable or constant bound at module scope);
        #  - a value that is a re-importable external module attribute whose
        #    import is *not* shipped yet (e.g. a global used by a nested local
        #    helper): we synthesize the import that provides it instead.
        # Both avoid a redundant (or, for unpicklable values, impossible) pickle.
        if _object_is_reexported_by_import(name, obj, bound_sources):
            return
        import_source = _object_import_source(name, obj)
        if import_source is not None:
            synthesized.add(f"from {import_source[0]} import {import_source[1]}")
            return
        bundled[name] = _serialize_value(name, obj)


def _bundle_module_members(
    func: Callable,
    bundled: dict[str, str],
    visited: set,
    bound_sources: Optional[dict[str, tuple[str, str]]] = None,
    synthesized: Optional[set[str]] = None,
) -> None:
    """
    Bundles members of local modules accessed as `module.attr` by the function
    (e.g. `utils.helpers.foo()`), so the task remains executable even when the
    local package is unavailable in the target environment.
    """
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(func)))
    except (TypeError, OSError, SyntaxError):
        return

    for name, module_obj in getattr(func, "__globals__", {}).items():
        if not isinstance(module_obj, types.ModuleType):
            continue
        if not _module_is_local(module_obj):
            continue
        # The qall task library itself is never bundled. It is available in
        # the target runtime and is not a user dependency - mirroring
        # `_is_tl_import`, which already keeps `import qall.*` out of the
        # transported imports. Without this guard, qall SDK members reached
        # through `qall.<attr>` chains (e.g. `qall.workflow` referenced by
        # the `@qall.workflow()` decorator, or `qall.run` called in a task
        # body) would be shipped as broken "local dependencies": bare function
        # source without the module imports its signatures need.
        if _is_tl_import(module_obj.__name__):
            continue

        for chain in _find_attribute_chains(tree, name):
            target = module_obj
            try:
                for part in chain:
                    target = getattr(target, part)
            except AttributeError:
                continue

            if isinstance(target, (types.ModuleType, TaskSpec)):
                continue

            dotted = ".".join((name, *chain))
            if dotted in bundled or id(target) in visited:
                continue
            _bundle_object(dotted, target, bundled, visited, bound_sources, synthesized)


def _bundle_local_dependencies(
    func: Callable,
    visited: set = None,
    bound_sources: Optional[dict[str, tuple[str, str]]] = None,
    synthesized: Optional[set[str]] = None,
) -> dict[str, str]:
    """
    Recursively discovers and extracts the source code of local variables,
    functions, and classes used by the given function.

    Args:
        func: The function whose dependencies are extracted.
        visited: Set of already-serialized object ids (used across recursive
            calls to avoid duplicates).
        bound_sources: Optional mapping from names bound by the shipped
            external imports to their ``(module, attribute)`` source, used to
            avoid redundantly serializing globals that a shipped import already
            re-provides as the same object (see import_bound_sources).
        synthesized: Optional set to which import statements for globals that
            are re-importable external module attributes (but whose import is
            not shipped) are added, instead of serializing them.

    Returns:
        A dictionary mapping the dependency name to its Python source code string.
    """
    if visited is None:
        visited = set()
    if synthesized is None:
        synthesized = set()

    bundled: dict[str, str] = {}

    try:
        # getclosurevars captures globals and nonlocals actually used inside the function
        closure_vars = inspect.getclosurevars(func)
    except TypeError:
        # Fails safely if the callable is a built-in or unsupported type
        return bundled

    # Combine globals and nonlocals to process them together
    dependencies = {**closure_vars.globals, **closure_vars.nonlocals}

    for name, obj in dependencies.items():
        if name in bundled:
            continue
        if not isinstance(obj, (types.FunctionType, type, types.ModuleType, TaskSpec)):
            # CUDA-Q Stub corner case handling
            if kernel_src := _extract_cudaq_kernel_source(func, name):
                bundled[name] = kernel_src
                synthesized.add("import cudaq")
                continue
        _bundle_object(name, obj, bundled, visited, bound_sources, synthesized)

    # Transport members of local modules accessed as `module.attr`.
    _bundle_module_members(func, bundled, visited, bound_sources, synthesized)

    return _reorder_dependencies(bundled)


def _assignment_targets_dotted_key(source: str, key: str) -> bool:
    """True if `source` assigns the dotted name itself (e.g. `mylib.P = ...`)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Attribute) and ast.unparse(target) == key:
                return True
    return False


def _exec_local_dependency(key: str, source: str, namespace: dict) -> None:
    """
    Executes a bundled local dependency into `namespace`. Dotted keys (members of
    local modules) get their intermediate namespace objects created on the fly.
    """
    if "." not in key:
        exec(source, namespace)
        return

    parts = key.split(".")
    container = namespace
    for part in parts[:-1]:
        if part not in container or not isinstance(
            container[part], types.SimpleNamespace
        ):
            container[part] = types.SimpleNamespace()
        container = vars(container[part])

    # Serialized values use a dotted assignment target (`mylib.P = cloudpickle
    # .loads(...)`), which must run in the namespace that holds the chain
    # objects so `mylib` resolves to its SimpleNamespace.
    if _assignment_targets_dotted_key(source, key):
        exec(source, namespace)
        return

    # The leaf namespace is a bare dict with no globals: seed the same helpers
    # used by the reconstruction namespace so cloudpickle-based values can be
    # decoded inside definitions if needed.
    container.setdefault("__builtins__", builtins)
    container.setdefault("cloudpickle", cloudpickle)
    container.setdefault("base64", base64)
    exec(source, container)


def _inject_referenced_tasks(namespace: dict, task_map: dict[str, "TaskSpec"]) -> None:
    """
    For every function living in `namespace` (the reconstructed task plus its
    bundled dependencies), resolves global names that refer to a known qall
    task by injecting the task's callable into the namespace.

    Global references are read directly from ``__code__.co_names`` rather than
    from ``inspect.getclosurevars``: after a JSON round-trip the referenced
    name is precisely the one that is *missing* from the namespace, so
    ``getclosurevars`` (which only reports resolvable globals) would hide the
    very names we are trying to inject.

    Bundled module members are stored in ``SimpleNamespace`` containers by
    ``_exec_local_dependency``; injection recurses into them so a member that
    itself calls a task (e.g. ``helpers.via_module`` -> ``compute``) resolves.
    """
    funcs = [
        value for value in namespace.values() if isinstance(value, types.FunctionType)
    ]
    for fn in funcs:
        code = getattr(fn, "__code__", None)
        if code is None:
            continue
        for name in code.co_names:
            if name in namespace:
                continue
            task = task_map.get(name)
            if task is None or task.func is None:
                continue
            namespace[name] = task.func

    for value in namespace.values():
        if isinstance(value, types.SimpleNamespace):
            _inject_referenced_tasks(vars(value), task_map)


def _extract_cudaq_kernel_source(func: Callable, name: str) -> Optional[str]:
    """
    Extracts `@cudaq.kernel` function source from `func`'s defining file.

    Corner case: Because `cudaq` is heavy and C++-backed, compiling a workflow locally
    when `cudaq` is missing triggers `lenient_imports`. `lenient_imports` turns `bell`
    into a `_StubProxy`. A stub proxy cannot be inspected normally, so it would just get
    pickled. This fallback parses the AST of the file to grab the actual Python source code
    of the `@cudaq.kernel` function, so it can be shipped and properly compiled on the
    remote daemon.
    """
    try:
        src_file = inspect.getsourcefile(func)
        if not src_file or not Path(src_file).exists():
            return None
        tree = ast.parse(Path(src_file).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, TypeError):
        return None

    for node in tree.body:
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == name
        ):
            for dec in node.decorator_list:
                expr = dec.func if isinstance(dec, ast.Call) else dec
                dec_name = ast.unparse(expr)
                if dec_name == "kernel" or dec_name.endswith(".kernel"):
                    return ast.unparse(node)
    return None

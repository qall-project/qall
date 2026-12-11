import base64
from pathlib import Path
import requests

from qall import workflow

# This example needs the prior setup of a dataloader named 'local_minio' binding to -> 'minio_path'
# i.e.: qall dataloader add local_minio s3://<your_bucket> minio_path/ --key=minioadmin --secret=minioadmin --endpoint_url=http://127.0.0.1:9000
# Above are default credentials when running a local minio instance, change them as needed.
# Remote dataloaders are mounted by the daemon through the rclone Docker volume plugin:
# dst='minio_path' is visible as '/minio_path' inside the task. Run `qall dataloader setup` once
# to check/install the host prerequisites (fuse + rclone plugin).


@workflow(dataloaders=["local_minio"])
def main():

    base_path = Path("/minio_path")

    try:
        base_path.glob("*")
    except Exception as e:
        print(
            "Could not contact datloader named 'local_minio'. Launch a minio instance and ensure proper setup through qall CLI (qall add local_minio [...])."
        )
        raise e

    response = requests.get(
        "https://www-uploads.scaleway.com/Quantum_as_a_service_Illustration_Keyvisual_d2bb03f116.png"
    )
    raw_image = response.content
    b64_image = base64.b64encode(raw_image)

    img_path = base_path / "images" / "awesomeness.webp"
    img_path.parent.mkdir(parents=True, exist_ok=True)

    img_path.write_bytes(raw_image)
    print("An eternity later...")

    dataloaded_b64_image = base64.b64encode(
        img_path.read_bytes()
    )
    assert (
        dataloaded_b64_image == b64_image
    ), "The uploaded image is different than the original image."
    print("Image successfully processed!")

    return dataloaded_b64_image

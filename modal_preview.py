"""Run a temporary Cloudflare preview of the authenticated HelioLoop gateway."""
import os
import subprocess

import modal


app = modal.App("helioloop-preview")
registry = modal.Dict.from_name("helioloop-live")
gateway_secret = modal.Secret.from_name("helioloop-login", required_keys=["HELIOLOOP_PASSWORD"])

image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("ca-certificates", "curl")
    .run_commands(
        "curl --fail --silent --show-error --location --retry 3 "
        "https://github.com/cloudflare/cloudflared/releases/download/2026.12.0/cloudflared-linux-amd64 "
        "--output /usr/local/bin/cloudflared",
        "echo '55a73f40dfac9bee4a3bde83d8e8ff9364ba35816c4921adca949dc4fb9ba3ef  "
        "/usr/local/bin/cloudflared' | sha256sum -c",
        "chmod 0755 /usr/local/bin/cloudflared",
    )
    .add_local_file("gateway.py", "/root/gateway.py")
    .add_local_file("operations.py", "/root/operations.py")
    .add_local_file("lab_ui.py", "/root/lab_ui.py")
)


@app.function(image=image, secrets=[gateway_secret], timeout=31 * 60, max_containers=1)
def quick_tunnel():
    from gateway import serve

    with serve(0, registry, os.environ["HELIOLOOP_PASSWORD"], "127.0.0.1") as gateway:
        try:
            subprocess.run(
                [
                    "/usr/local/bin/cloudflared", "tunnel", "--no-autoupdate",
                    "--protocol", "http2", "--url", f"http://127.0.0.1:{gateway.server_port}",
                ],
                env={"PATH": "/usr/bin:/bin", "HOME": "/tmp"},
                timeout=30 * 60,
                check=True,
            )
        except subprocess.TimeoutExpired:
            print("The 30-minute Cloudflare preview ended.", flush=True)
        finally:
            gateway.shutdown()

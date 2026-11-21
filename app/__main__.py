import os

import uvicorn


if __name__ == "__main__":
    host = os.environ.get("PRISM_HOST") or os.environ.get("PAPERTRAIL_HOST", "127.0.0.1")
    port_str = (
        os.environ.get("PRISM_WORKER_PORT")
        or os.environ.get("PAPERTRAIL_PORT")
        or os.environ.get("PRISM_PORT", "8000")
    )
    port = int(port_str)
    uvicorn.run("app.main:app", host=host, port=port, reload=False)

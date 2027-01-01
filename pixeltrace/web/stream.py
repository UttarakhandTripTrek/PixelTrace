"""Push dashboard state over a read-only Server-Sent Events connection."""

from time import sleep

from ..identity import dump


def stream(handler, watcher, pipeline_status):
    handler.connection.settimeout(10)
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()

    def send(state):
        handler.wfile.write(("data: " + dump(state) + "\n\n").encode("utf-8"))

    try:
        cursor = watcher.updates.cursor() if watcher else 0
        handler.wfile.write(b"retry: 1500\n\n")
        state = {"pipeline": pipeline_status(), "match": watcher.match_job.status() if watcher else {"status": "idle"}}
        send(state)
        while watcher:
            cursor, channels = watcher.updates.wait(cursor, 15)
            if not channels:
                handler.wfile.write(b": keepalive\n\n")
                continue
            changed = {}
            for channel in channels:
                value = pipeline_status() if channel == "pipeline" else watcher.match_job.status()
                if value != state[channel]:
                    changed[channel] = value
            if changed:
                send(changed)
                state.update(changed)
            # Bound updates during bursts without polling while idle.
            sleep(0.08)
    except OSError:
        # A closed or slow tab only ends its subscription.
        return

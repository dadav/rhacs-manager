from fastapi import Request


def is_ui_request(request: Request) -> bool:
    """The same-origin SPA sends a browser fetch. Authorization is resolved separately."""
    return (
        request.headers.get("sec-fetch-site") == "same-origin"
        and request.headers.get("sec-fetch-mode") == "cors"
        and request.headers.get("sec-fetch-dest") == "empty"
    )

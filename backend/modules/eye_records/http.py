from fastapi import Response


def private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"

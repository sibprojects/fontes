from fastapi import HTTPException, Request, status

READ_ONLY = "This is a read-only demo: documents cannot be added or removed"
PRIVATE_HISTORY = "In the demo, each visitor sees only their own questions"


def refuse_document_writes(request: Request) -> None:
    if request.app.state.demo:
        raise HTTPException(status.HTTP_403_FORBIDDEN, READ_ONLY)


def refuse_shared_history(request: Request) -> None:
    if request.app.state.demo:
        raise HTTPException(status.HTTP_403_FORBIDDEN, PRIVATE_HISTORY)

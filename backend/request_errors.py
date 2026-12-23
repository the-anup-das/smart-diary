"""For endpoints that take a key: an error about the request must not repeat what was sent."""
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute


class NoInputInErrors(APIRoute):
    """FastAPI's own 422 quotes the value it refused. Here it says only where the value was and what is wrong with it."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def without_input(request):
            try:
                return await handler(request)
            except RequestValidationError as e:
                raise RequestValidationError([{key: error[key] for key in ("type", "loc", "msg")} for error in e.errors()]) from None

        return without_input

from rest_framework.views import exception_handler


def _first_error_message(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("url", "retailer", "product_id", "non_field_errors"):
            if key in value:
                message = _first_error_message(value[key])
                if message:
                    return message
        for detail in value.values():
            message = _first_error_message(detail)
            if message:
                return message
    if isinstance(value, (list, tuple)):
        for detail in value:
            message = _first_error_message(detail)
            if message:
                return message
    return ""


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return response
    original = response.data
    if isinstance(original, dict) and "detail" in original:
        message = str(original["detail"])
    elif isinstance(original, str):
        message = original
    else:
        message = _first_error_message(original) or "Confira os campos enviados."
    response.data = {
        "error": {
            "code": getattr(exc, "default_code", "request_error"),
            "message": message,
            "details": original if isinstance(original, (dict, list)) else {},
        }
    }
    return response

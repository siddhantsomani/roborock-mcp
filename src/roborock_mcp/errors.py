"""Actionable errors that are safe to show to an assistant."""


class RoborockMcpError(Exception):
    """A failure the assistant can explain and recover from."""


NOT_LOGGED_IN = (
    "Not logged in. Call roborock_request_login_code with your Roborock account email, "
    "then roborock_complete_login with the 6-digit code from that email."
)


def unsupported_protocol(name: str, protocol: str, model: str) -> RoborockMcpError:
    return RoborockMcpError(
        f"{name} uses protocol {protocol} ({model}), which this server cannot control. "
        "Only V1 protocol vacuums are supported."
    )


def unsupported_feature(action: str, name: str, model: str, reason: str) -> RoborockMcpError:
    return RoborockMcpError(f"{action} is not supported on {name} ({model}). {reason}")

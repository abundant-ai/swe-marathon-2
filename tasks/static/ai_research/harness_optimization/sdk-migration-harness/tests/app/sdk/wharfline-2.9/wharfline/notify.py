"""Customer notifications."""


def sms(client, to, text):
    """Send one text message."""
    return client.post("/notify/sms", {"to": to, "text": text})

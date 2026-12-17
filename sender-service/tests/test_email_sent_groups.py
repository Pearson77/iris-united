from email import policy
import pytest
from src.services.email_transport import build_message


def test_size_limit_uses_the_same_crlf_bytes_as_smtp_and_sent_copy():
    arguments = dict(recipient="enbo0126-iripnews@mirea.ru", subject="Собрание",
                     content="<b>В-213</b>\n" * 50, message_id="<size-boundary@mirea.ru>")
    message = build_message(**arguments)
    lf_size = len(message.as_bytes())
    assert len(message.as_bytes(policy=policy.SMTP)) > lf_size
    with pytest.raises(ValueError, match="размер"):
        build_message(**arguments, max_message_bytes=lf_size)

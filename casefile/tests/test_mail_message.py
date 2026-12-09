from casefile.mail.message import extract_links, html_to_text, parse_eml, sender_domain
from tests.mailkit import SENT, make_eml, tiny_pdf


def test_plain_email():
    m = parse_eml(
        make_eml(
            "Re: request",
            "Your request P26-0042 was received.\nDownload: https://share.example.invalid/abc123.",
        ),
        source="eml",
    )
    assert m.message_id == "<m1@exampleton-pd.invalid>"
    assert m.received_at == SENT
    assert m.subject == "Re: request"
    assert m.links == ["https://share.example.invalid/abc123"]  # trailing '.' stripped
    assert "P26-0042" in m.text


def test_html_only_email_keeps_hrefs_and_drops_scripts():
    html = (
        "<html><style>p{}</style><script>alert(1)</script><p>Your records are ready.</p>"
        "<p><a href='https://evidence.example.invalid/share/XYZ'>Click here</a></p>"
        "<p>Fee:&nbsp;$37.50</p></html>"
    )
    m = parse_eml(make_eml("Records ready", html=html), source="eml")
    assert "Your records are ready." in m.text and "alert" not in m.text and "p{}" not in m.text
    assert "Fee: $37.50" in m.text
    assert m.links == ["https://evidence.example.invalid/share/XYZ"]


def test_prefers_plain_part_but_collects_html_links():
    raw = make_eml("x", "plain body", html="<a href='https://a.example.invalid/1'>x</a>")
    m = parse_eml(raw, source="eml")
    assert m.text == "plain body"
    assert m.links == ["https://a.example.invalid/1"]


def test_pdf_and_text_attachments_are_extracted():
    raw = make_eml(
        "Invoice",
        "See attached.",
        attachments=[
            ("invoice.pdf", "application/pdf", tiny_pdf("Amount due 42.75 by December 20")),
            ("note.txt", "text/plain", b"reference P26-0042"),
        ],
    )
    m = parse_eml(raw, source="eml")
    assert [a.filename for a in m.attachments] == ["invoice.pdf", "note.txt"]
    full = m.full_text()
    assert "Amount due 42.75" in full and "reference P26-0042" in full


def test_missing_message_id_falls_back_to_hash():
    raw = make_eml("x", "y").replace(b"Message-ID: <m1@exampleton-pd.invalid>\n", b"")
    m = parse_eml(raw, source="eml")
    assert len(m.message_id) == 64


def test_helpers():
    assert html_to_text("<p>a</p><p>b</p>")[0] == "a\n\nb"
    assert extract_links("see (https://x.invalid/a), ok") == ["https://x.invalid/a"]
    assert sender_domain("Records <REC@City.Example.invalid>") == "city.example.invalid"
    assert sender_domain(None) is None

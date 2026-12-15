"""Plantillas de correo reales: escapado, datos obligatorios, idioma y asunto."""

from pathlib import Path

import pytest

from app.infrastructure.adapters.email import JinjaEmailTemplates

TEMPLATES = JinjaEmailTemplates()
ATTACK = '<script>alert("x")</script> & Cia'


def test_renders_html_text_and_subject() -> None:
    email = TEMPLATES.render("test_delivery", "es", {"name": "Ana"})
    assert "Hola, Ana." in email.html
    assert "Hola, Ana." in email.text
    # El codigo fuente es ASCII: el acento del asunto se comprueba por prefijo.
    assert email.subject.startswith("Prueba de env")
    assert "<html" in email.html
    assert "<html" not in email.text


def test_html_escapes_user_data_but_text_does_not() -> None:
    email = TEMPLATES.render("test_delivery", "es", {"name": ATTACK})
    assert "<script>" not in email.html
    assert "&lt;script&gt;" in email.html
    # En texto plano, escapar mostraria "&amp;" literal al lector.
    assert ATTACK in email.text


def test_a_missing_variable_fails_instead_of_sending_a_blank() -> None:
    with pytest.raises(ValueError, match="name"):
        TEMPLATES.render("test_delivery", "es", {})


def test_unknown_template_fails() -> None:
    with pytest.raises(LookupError, match="nope"):
        TEMPLATES.render("nope", "es", {})


def test_picks_the_requested_language() -> None:
    email = TEMPLATES.render("test_delivery", "en-GB", {"name": "Ann"})
    assert email.subject == "Voy a Reformar delivery test"
    assert 'lang="en"' in email.html


def test_unsupported_language_falls_back_to_spanish() -> None:
    assert TEMPLATES.render("test_delivery", "fr", {"name": "Ann"}).subject.startswith("Prueba")


def test_subject_is_a_single_line_even_with_hostile_data(tmp_path: Path) -> None:
    folder = tmp_path / "es"
    folder.mkdir()
    (folder / "t.html").write_text("<p>{{ name }}</p>")
    (folder / "t.txt").write_text("{{ name }}")
    (folder / "t.subject.txt").write_text("Hola {{ name }}")
    email = JinjaEmailTemplates(directory=tmp_path).render(
        "t", "es", {"name": "Ana\r\nBcc: evil@example.com"}
    )
    assert "\n" not in email.subject
    assert "\r" not in email.subject


def test_layout_uses_the_public_web_url_for_logo_and_links() -> None:
    email = JinjaEmailTemplates(public_web_url="https://voyareformar.example/").render(
        "test_delivery", "es", {"name": "Ana"}
    )
    assert 'src="https://voyareformar.example/email-logo-voyareformar.png"' in email.html
    assert 'href="https://voyareformar.example"' in email.html
    assert "{{" not in email.html
    assert "{%" not in email.html


def test_layout_has_preheader_alt_text_and_both_languages() -> None:
    for locale in ("es", "en"):
        html = TEMPLATES.render("test_delivery", locale, {"name": "Ana"}).html
        assert "display:none" in html
        assert 'alt="Voy a Reformar"' in html


def test_daily_digest_escapes_lead_details_in_html_but_not_in_text() -> None:
    lead = {
        "title": "Arreglo d'armario",
        "category": "Carpinteria",
        "services": "Armarios & <b>vestidores</b>",
        "place": "Madrid 28001",
        "property_type": "flat",
        "schedule": "asap",
        "remaining_slots": 2,
        "max_purchases": 3,
        "price": "12,00 EUR",
        "url": "https://voyareformar.example/es/proyectos/1",
    }
    context = {
        "leads": [lead],
        "total": 1,
        "extra": 0,
        "list_url": "https://voyareformar.example/es/proyectos",
        "profile_url": "https://voyareformar.example/es/perfil",
        "unsubscribe_url": "https://voyareformar.example/es/baja-resumen?token=t",
    }
    for locale in ("es", "en"):
        email = TEMPLATES.render("daily_digest", locale, context)
        assert "Armarios &amp; &lt;b&gt;vestidores&lt;/b&gt;" in email.html
        assert "<b>vestidores</b>" not in email.html
        assert "Armarios & <b>vestidores</b>" in email.text
        assert "&amp;" not in email.text
    text = TEMPLATES.render("daily_digest", "es", context).text
    assert "Piso · Plazo: Lo antes posible\n  Quedan 2 de 3 plazas" in text


def test_lead_completed_escapes_client_data_in_html_and_labels_the_type() -> None:
    context = {
        "client_first_name": "Ana",
        "lead_title": "Cocina <b>nueva</b> & bano",
        "individual": False,
        "professionals": [
            {"name": "Reformas O'Neil & Hijos", "type": "self_employed", "phone": "+34600111222"},
            {"name": "Sin tipo", "type": "", "phone": "+34600333444"},
        ],
    }
    for locale, label in (("es", "Autónomo"), ("en", "Self-employed")):
        email = TEMPLATES.render("lead_completed", locale, context)
        assert "Cocina <b>nueva</b> & bano" in email.text
        assert "<b>nueva</b>" not in email.html
        assert "&lt;b&gt;nueva&lt;/b&gt;" in email.html
        assert label in email.text
        assert label in email.html
        assert "+34600333444" in email.text
        assert "\n" not in email.subject


def test_lead_completed_explains_which_notice_was_sent() -> None:
    context = {
        "client_first_name": "Ana",
        "lead_title": "Cocina",
        "professionals": [{"name": "Reformas Ana", "type": "company", "phone": "+34600111222"}],
    }
    for locale, first_day, purchase in (
        ("es", "primeras 24 horas", "Un profesional ha comprado"),
        ("en", "first 24 hours", "A professional has bought"),
    ):
        summary = TEMPLATES.render("lead_completed", locale, {**context, "individual": False})
        individual = TEMPLATES.render("lead_completed", locale, {**context, "individual": True})
        assert first_day in summary.text
        assert first_day in summary.html
        assert purchase in individual.subject
        assert purchase in individual.text
        assert purchase in individual.html
        assert first_day not in individual.text

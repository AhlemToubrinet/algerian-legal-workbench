"""agentic/draft/view.py: the draft as the interface reads it, from either route's markdown."""
from agentic.draft import tool_route, view
from test_draft_end_to_end import B01, offline, rt  # noqa: F401 (fixtures)

TOOL_MD = """## Projet

**Demande d'octroi d'un terrain**

### Objet

Objet : demande d'octroi d'un terrain [S1].

### Terrain

La société sollicite un terrain situé dans [À COMPLÉTER : zone], wilaya de Blida [S2-R](https://x/a.pdf#page=3) [S1].

## Fondement juridique

1. Loi fictive [S1]

## Points à compléter ou à vérifier

- [À COMPLÉTER : zone] — non mentionné dans le brief

## Avertissement

Ce projet doit être relu.
"""

PROSE_MD = """## Projet

### Article 1 · Objet

Le présent contrat est conclu à durée déterminée [S3].

### Article 2 · Durée

Le contrat est conclu pour six (6) mois.

## Avertissement

À relire.
"""


def fake_passage(pool, tag, lang):
    return None if tag == "S9" else (f"part-{tag}", {"ref": f"Réf {tag}", "text": "…", "tag": tag})


def test_tool_route_markdown(monkeypatch):
    monkeypatch.setattr(view, "passage", fake_passage)
    v = view.build(object(), "fr", TOOL_MD, route="tool")
    assert v["refused"] is False and v["title"] == "Demande d'octroi d'un terrain"
    assert [a["label"] for a in v["articles"]] == ["Objet", "Terrain"]
    t = v["articles"][1]
    assert "[S" not in t["text"] and "[À COMPLÉTER : zone]" in t["text"] and "https://" not in t["text"]
    assert t["passage_id"] == "part-S2-R" and t["ref"] == "Réf S2-R"            # its first tag
    assert set(v["passages"]) == {"part-S1", "part-S2-R"}
    assert v["missing"] == ["[À COMPLÉTER : zone] — non mentionné dans le brief"]
    assert v["warning"] == "Ce projet doit être relu."


def test_prose_route_markdown(monkeypatch):
    monkeypatch.setattr(view, "passage", fake_passage)
    v = view.build(object(), "fr", PROSE_MD, route="prose_fallback")
    assert [a["label"] for a in v["articles"]] == ["Article 1 · Objet", "Article 2 · Durée"]
    assert v["articles"][0]["passage_id"] == "part-S3"
    assert v["articles"][1]["passage_id"] is None and v["articles"][1]["ref"] == ""


def test_unresolvable_tags_and_no_pool():
    v = view.build(None, "fr", PROSE_MD)
    assert all(a["passage_id"] is None for a in v["articles"]) and v["passages"] == {}


def test_arabic_layout(monkeypatch):
    monkeypatch.setattr(view, "passage", fake_passage)
    md = "## المسودة\n\n### الموضوع\n\nطلب منح قطعة أرض [S1].\n\n## تنبيه\n\nيجب المراجعة.\n"
    v = view.build(object(), "ar", md)
    assert v["articles"] == [{"label": "الموضوع", "text": "طلب منح قطعة أرض.", "ref": "Réf S1",
                              "passage_id": "part-S1"}]
    assert v["warning"] == "يجب المراجعة."


def test_refusal_always_has_a_list():
    assert view.build(None, "fr", "Hors du champ.", refused=True) == {
        "refused": True, "message": "Hors du champ.", "articles": []}
    assert view.build(None, "fr", "")["articles"] == []


def test_run_result_carries_the_view(offline, rt):
    """run() attaches the view whichever route answered (here use_llm=False: no model)."""
    import asyncio
    from agentic import graph
    from agentic.budget import Budget
    state = graph.new_state(B01, ".", Budget.batch_task())
    r = asyncio.run(tool_route.run(state, rt, use_llm=False))
    assert isinstance(r["view"]["articles"], list) and "refused" in r["view"]

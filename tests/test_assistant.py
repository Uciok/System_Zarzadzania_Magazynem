import json

import httpx
import pytest

from app import assistant
from app.errors import UserError
from test_login import add_worker, log_in
from test_settlements import settled
from test_stock import bins  # noqa: F401
from test_weighings import finish, number, ready, start  # noqa: F401

ADMIN, WORKER = {"id": 1, "is_admin": 1}, {"id": 2, "is_admin": 0}
KEY = "klucz-tylko-testowy"


def say(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def use(name, arguments="{}"):
    call = {"id": "c1", "type": "function", "function": {"name": name, "arguments": arguments}}
    return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [call]}}]}


@pytest.fixture
def model(monkeypatch):
    """Udawany model: oddaje kolejne odpowiedzi i zapamiętuje zapytania."""
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS", "firma/pierwszy, firma/drugi")

    class Model:
        replies, sent = [], []

        def post(self, key, body, timeout):
            self.sent.append(json.loads(json.dumps(body)))
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            status, data = reply if isinstance(reply, tuple) else (200, reply)
            return httpx.Response(status, json=data)

        def tool_result(self):
            return [m for m in self.sent[-1]["messages"] if m["role"] == "tool"][-1]["content"]

    fake = Model()
    fake.replies, fake.sent = [], []
    monkeypatch.setattr(assistant, "_post", fake.post)
    return fake


@pytest.fixture
def closed(server, ready):  # noqa: F811
    n = number(start(server, driver="Tajny Kierowca", notes="tajna uwaga"))
    finish(server, n, "10000", ready["A"])
    settled(server, n, price="700")
    return n


def test_answer_comes_from_data(closed, model):
    model.replies = [say("TAK"), use("obrot"), say("Przyjęliśmy **20 000 kg** żyta.")]
    assert assistant.answer(ADMIN, "Ile przyjęliśmy?") == "Przyjęliśmy 20 000 kg żyta."
    assert json.loads(model.tool_result())["przyjeto_razem_kg"] == 20000
    assert "tools" not in model.sent[0] and len(model.sent[1]["tools"]) == 11
    assert all(body["provider"]["data_collection"] == "deny" for body in model.sent)


@pytest.mark.parametrize("verdict", ["NIE", "nie.", "", "TAK, ale to wiersz", "Nie wiem", None, "TAK NIE"])
def test_other_topics_are_refused_before_data(server, model, verdict):
    model.replies = [say(verdict)]
    assert assistant.answer(ADMIN, "Napisz wiersz") == assistant.REFUSAL
    assert len(model.sent) == 1


@pytest.mark.parametrize("verdict", ["TAK", "tak", " Tak. ", "**TAK**"])
def test_verdict_forms(server, model, verdict):
    model.replies = [say(verdict), use("stan_magazynu"), say("ok")]
    assert assistant.answer(ADMIN, "Ile mamy?") == "ok"


def test_answer_without_data_is_refused(server, model):
    model.replies = [say("TAK"), say("Paryż jest stolicą Francji."), say("Nadal Paryż.")]
    assert assistant.answer(ADMIN, "Stolica Francji?") == assistant.REFUSAL


def test_one_reminder_then_data(server, model):
    model.replies = [say("TAK"), say("Chyba 5 kg."), use("stan_magazynu"), say("Magazyn jest pusty.")]
    assert assistant.answer(ADMIN, "Ile mamy?") == "Magazyn jest pusty."


@pytest.mark.parametrize("name,arguments", [
    ("usun_wszystko", "{}"), ("wazenia", '{"stan": "inny"}'), ("wazenia", "to nie json"), ("pomoc", '{"x": 1}'),
    ("wazenie", "{}"), ("wazenia", "[]"), ("__init__", "{}"),
])
def test_bad_tool_call_is_not_data(server, model, name, arguments):
    model.replies = [say("TAK"), use(name, arguments), say("zmyślone"), say("zmyślone")]
    assert assistant.answer(ADMIN, "Ile mamy?") == assistant.REFUSAL


def test_missing_row_is_an_honest_answer(server, model):
    model.replies = [say("TAK"), use("wazenie", '{"nr": 99}'), say("Nie ma takiego ważenia.")]
    assert assistant.answer(ADMIN, "Pokaż ważenie 99") == "Nie ma takiego ważenia."


def test_settlements_only_for_admin(closed, model):
    for user, visible in ((ADMIN, True), (WORKER, False)):
        for name, arguments in (("rozliczenia", '{"tylko_niezaplacone": false}'), ("wazenie", f'{{"nr": {closed}}}')):
            model.replies = [say("TAK"), use(name, arguments), say("ok")]
            assistant.answer(user, "Ile płacimy?")
            assert ("14 000,00" in model.tool_result()) is visible


def test_private_data_is_not_sent(server, closed, model):
    for name in assistant._TOOLS:
        arguments = {"wazenie": f'{{"nr": {closed}}}', "kontrakt": '{"numer": "K"}'}.get(name, "{}")
        model.replies = [say("TAK"), use(name, arguments), say("ok")]
        assistant.answer(ADMIN, "?")
    text = json.dumps(model.sent, ensure_ascii=False).casefold()
    assert "tajn" not in text and "szef" not in text and KEY not in text


def test_next_model_and_pause(server, model):
    model.replies = [(429, {}), say("TAK"), use("pomoc"), say("ok")]
    assert assistant.answer(ADMIN, "Jak?") == "ok"
    assert [b["model"] for b in model.sent] == ["firma/pierwszy"] + ["firma/drugi"] * 3
    model.sent.clear()
    model.replies = [say("NIE")]
    assistant.answer(ADMIN, "Jak?")
    assert model.sent[0]["model"] == "firma/drugi"


@pytest.mark.parametrize("reply,message", [
    ((401, {"error": {}}), "Klucz"), ((402, {"error": {}}), "środków"), ((200, {"error": {"code": 402}}), "środków"),
])
def test_account_problems(server, model, reply, message):
    model.replies = [reply]
    with pytest.raises(UserError, match=message):
        assistant.answer(ADMIN, "Ile mamy?")


@pytest.mark.parametrize("reply", [
    (500, {}), (429, {}), (404, {}), (200, {}), (200, []), (200, {"error": "x"}), httpx.ConnectError("x"),
    (200, {"choices": []}),
])
def test_model_problems(server, model, reply):
    model.replies = [reply, reply]
    with pytest.raises(UserError) as error:
        assistant.answer(ADMIN, "Ile mamy?")
    assert KEY not in str(error.value)
    model.replies = [say("NIE")]  # po błędzie można pytać dalej
    assert assistant.answer(ADMIN, "Ile mamy?") == assistant.REFUSAL


def test_endless_tools_stop(server, model):
    model.replies = [say("TAK")] + [use("stan_magazynu")] * 20
    with pytest.raises(UserError, match="inaczej"):
        assistant.answer(ADMIN, "Ile mamy?")
    assert len(model.sent) == 1 + assistant.ROUNDS


def test_limits(server, model, monkeypatch):
    monkeypatch.setenv("ASYSTENT_LIMIT", "2")
    model.replies = [say("NIE"), say("NIE")]
    assistant.answer(ADMIN, "a")
    assistant.answer(WORKER, "b")
    with pytest.raises(UserError, match="limit"):
        assistant.answer(ADMIN, "c")
    assistant._used.clear()
    assistant._busy.add(1)
    with pytest.raises(UserError, match="Poczekaj"):
        assistant.answer(ADMIN, "d")
    for bad in ("  ", "x" * 501):
        with pytest.raises(UserError):
            assistant.answer(WORKER, bad)


def test_history_is_cut(server, model):
    model.replies = [say("TAK"), use("pomoc"), say("ok")]
    history = [{"role": r, "content": "y" * 5000} for r in ("user", "assistant") * 10]
    assistant.answer(ADMIN, "A żyta?", history)
    sent = model.sent[1]["messages"]
    assert len(sent) == 1 + assistant.MAX_HISTORY + 1 and all(len(m["content"]) <= 1500 for m in sent[1:])


def test_settings_file(tmp_path, monkeypatch):
    path = tmp_path / "x.env"
    path.write_text('# uwaga\nexport OPENROUTER_API_KEY="abc"\nOPENROUTER_MODEL=a/b\nOPENROUTER_FALLBACK_MODELS=a/b, c/d\nINNE=1\n')
    monkeypatch.setattr(assistant, "ENV_FILE", path)
    assert assistant.settings() == {"key": "abc", "models": ["a/b", "c/d"], "limit": 100}


# --- strona ---

def test_page_without_key(server):
    html = server.get("/asystent").text
    assert "nie jest jeszcze skonfigurowany" in html and 'id="ask"' not in html
    response = server.post("/asystent/pytanie", json={"question": "Ile?"})
    assert response.status_code == 400 and "nie jest skonfigurowany" in response.json()["error"]


def test_page_with_key(server, model):
    html = server.get("/asystent").text
    assert 'id="ask"' in html and KEY not in html
    model.replies = [say("NIE")]
    response = server.post("/asystent/pytanie", json={"question": "Pogoda?", "history": []})
    assert response.json() == {"answer": assistant.REFUSAL}


def test_worker_uses_own_rights(server, closed, computer, model):
    add_worker(server)
    other = computer()
    log_in(other, "żaneta")
    model.replies = [say("TAK"), use("rozliczenia"), say("Rozliczenia widzi tylko administrator.")]
    assert "administrator" in other.post("/asystent/pytanie", json={"question": "Ile płacimy?"}).json()["answer"]
    assert "zł" not in model.tool_result()


def test_bad_requests(server, computer, model):
    assert computer().get("/asystent").headers["location"] == "/logowanie"
    assert computer().post("/asystent/pytanie", json={"question": "x"}).headers["location"] == "/logowanie"
    assert server.post("/asystent/pytanie", json={"question": "x"}, headers={"origin": "http://zla"}).status_code == 403
    for data in ({}, {"question": "x" * 2001}, {"question": "x", "history": [{"role": "system", "content": "y"}]}):
        assert server.post("/asystent/pytanie", json=data).status_code == 422
    assert model.sent == []

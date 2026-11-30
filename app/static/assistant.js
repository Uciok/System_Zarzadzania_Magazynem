// Rozmowa jest tylko w tej karcie. Odpowiedź wstawiamy jako tekst, nigdy jako HTML.
const chat = document.querySelector(".chat");
const talk = document.getElementById("talk");
const ideas = document.getElementById("ideas");
const form = document.getElementById("ask");
const field = form.elements.question;
const button = form.querySelector("button");
const history = [];

function say(kind, text) {
  const item = document.createElement("li");
  item.className = kind;
  item.textContent = text;
  talk.append(item);
  item.scrollIntoView({ block: "nearest" });
  return item;
}

async function ask(question) {
  ideas.hidden = true;
  say("mine", question);
  const waiting = say("theirs wait", "Sprawdzam w magazynie…");
  button.disabled = true;
  for (const idea of ideas.children) idea.disabled = true;
  try {
    const response = await fetch("/asystent/pytanie", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, history: history.slice(-Number(chat.dataset.history)) }),
    });
    if (response.redirected) { location.href = "/logowanie"; return; }
    const data = await response.json();
    if (data.answer) {
      waiting.className = "theirs";
      waiting.textContent = data.answer;
      history.push({ role: "user", content: question }, { role: "assistant", content: data.answer });
    } else {
      waiting.className = "theirs wrong";
      waiting.textContent = data.error || "Nie udało się zadać pytania. Spróbuj ponownie.";
      field.value = question;
    }
  } catch {
    waiting.className = "theirs wrong";
    waiting.textContent = "Brak połączenia z serwerem. Spróbuj ponownie.";
    field.value = question;
  }
  button.disabled = false;
  waiting.scrollIntoView({ block: "nearest" });
  field.focus();
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const question = field.value.trim();
  if (!question || button.disabled) return;
  field.value = "";
  ask(question);
});
ideas.addEventListener("click", (event) => {
  if (event.target.matches("button") && !button.disabled) ask(event.target.textContent);
});

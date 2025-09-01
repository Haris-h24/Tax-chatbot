// ===== Config =====
const API_BASE = "http://127.0.0.1:8000"; // change if needed
const chatBox = document.getElementById("chatBox");
const userInput = document.getElementById("userInput");
const sendBtn = document.getElementById("sendBtn");
const sourcesList = document.getElementById("sourcesList");
const clearBtn = document.getElementById("clearBtn");
const copyBtn = document.getElementById("copyBtn");
const statusDot = document.getElementById("statusDot");

const profileBtn = document.getElementById("profileBtn");
const profileModal = document.getElementById("profileModal");
const pName = document.getElementById("pName");
const pRole = document.getElementById("pRole");
const pRegion = document.getElementById("pRegion");
const pTaxYear = document.getElementById("pTaxYear");
const pHW = document.getElementById("pHW");
const saveProfile = document.getElementById("saveProfile");

const darkToggle = document.getElementById("darkToggle");
const chips = document.querySelectorAll(".chip");

// ===== State =====
let lastAnswer = "";
const STORAGE_CHAT = "tax-chat-history";
const STORAGE_PROFILE = "tax-user-profile";
const STORAGE_THEME = "tax-theme";

// ===== Helpers =====
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text) n.textContent = text;
  return n;
}
function scrollDown() { chatBox.scrollTop = chatBox.scrollHeight; }
function autoGrow() {
  userInput.style.height = "auto";
  userInput.style.height = Math.min(userInput.scrollHeight, 180) + "px";
}
function setStatus(ok) { statusDot.style.background = ok ? "var(--success)" : "var(--danger)"; }

// Parse links in a string into anchor tags
function linkify(text) {
  const urlRegex = /(https?:\/\/[^\s)]+)(?![^<]*>)/g;
  return text.replace(urlRegex, (u) => `<a href="${u}" target="_blank" rel="noopener">${u}</a>`);
}

// ===== Chat rendering =====
function addMessage(who, html) {
  const row = el("div", "msg " + who);
  const avatar = el("div", "avatar");
  avatar.textContent = who === "user" ? "🧑" : "🤖";
  const bubble = el("div", "bubble");
  bubble.innerHTML = html;
  row.append(avatar, bubble);
  chatBox.appendChild(row);
  scrollDown();
}

function addTyping() {
  const row = el("div", "msg bot");
  row.id = "typing";
  row.innerHTML = `
    <div class="avatar">🤖</div>
    <div class="bubble"><span class="dots">Typing</span></div>
  `;
  chatBox.appendChild(row);
  scrollDown();
}
function removeTyping() {
  const t = document.getElementById("typing");
  if (t) t.remove();
}

// ===== Persistence =====
function saveChat() { localStorage.setItem(STORAGE_CHAT, chatBox.innerHTML); }
function loadChat() {
  const html = localStorage.getItem(STORAGE_CHAT);
  if (html) chatBox.innerHTML = html;
}
function saveProfileState() {
  const p = {
    name: pName.value || null,
    role: pRole.value || null,
    region: pRegion.value || "England/Wales",
    tax_year: pTaxYear.value || "2024/25",
    homeworking_method: pHW.value || null,
  };
  localStorage.setItem(STORAGE_PROFILE, JSON.stringify(p));
  return p;
}
function getProfile() {
  try { return JSON.parse(localStorage.getItem(STORAGE_PROFILE)) || {}; }
  catch { return {}; }
}
function fillProfileForm() {
  const p = getProfile();
  pName.value = p.name || "";
  pRole.value = p.role || "";
  pRegion.value = p.region || "England/Wales";
  pTaxYear.value = p.tax_year || "2024/25";
  pHW.value = p.homeworking_method || "";
}

// ===== Send flow =====
async function sendMessage(message) {
  const text = (message ?? userInput.value).trim();
  if (!text) return;

  // Build “profile-aware” payload by prefixing the message (backend just receives one string)
  const p = getProfile();
  const profileBlock = Object.entries(p).filter(([,v])=>v).map(([k,v])=>`${k}: ${v}`).join(", ");
  const finalMessage = profileBlock
    ? `${text}\n\n[USER PROFILE] ${profileBlock}`
    : text;

  // UI
  addMessage("user", escapeHtml(text));
  userInput.value = "";
  autoGrow();
  addTyping();
  sourcesList.innerHTML = "";
  setStatus(false);

  try {
    const res = await fetch(`${API_BASE}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: finalMessage }),
    });

    const data = await res.json();
    removeTyping();
    if (!res.ok || !data || typeof data.reply !== "string") {
      throw new Error("Bad response");
    }

    // Try to pull “Sources:” lines if present (optional)
    const reply = data.reply.trim();
    lastAnswer = reply;
    const [body, sources] = splitSources(reply);
    addMessage("bot", linkify(escapeHtml(body)));
    setStatus(true);
    renderSources(sources);
  } catch (e) {
    removeTyping();
    addMessage("bot", "Sorry, there was an error connecting to the server.");
  } finally {
    saveChat();
  }
}

function splitSources(text) {
  const idx = text.lastIndexOf("\nSources:");
  if (idx === -1) return [text, []];
  const body = text.slice(0, idx).trim();
  const tail = text.slice(idx).split("\n").slice(1);
  const links = tail.map(l => (l.replace(/^•\s*/,"").trim())).filter(Boolean);
  return [body, links];
}

function renderSources(links) {
  sourcesList.innerHTML = "";
  if (!links.length) return;
  links.forEach(href => {
    const li = el("li");
    const a = el("a");
    a.href = href; a.target = "_blank"; a.rel = "noopener";
    a.textContent = href.length > 68 ? href.slice(0,65) + "…" : href;
    li.appendChild(a);
    sourcesList.appendChild(li);
  });
}

// ===== Utilities =====
function escapeHtml(s) {
  return s.replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[m]));
}

// ===== Events =====
sendBtn.addEventListener("click", () => sendMessage());
userInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault(); sendMessage();
  }
});
userInput.addEventListener("input", autoGrow);

clearBtn.addEventListener("click", () => {
  chatBox.innerHTML = ""; sourcesList.innerHTML = "";
  localStorage.removeItem(STORAGE_CHAT);
});

copyBtn.addEventListener("click", async () => {
  if (!lastAnswer) return;
  await navigator.clipboard.writeText(lastAnswer);
  copyBtn.textContent = "Copied!";
  setTimeout(()=>copyBtn.textContent="Copy last answer", 900);
});

chips.forEach(c => c.addEventListener("click", () => sendMessage(c.dataset.q)));

profileBtn.addEventListener("click", () => {
  fillProfileForm(); profileModal.showModal();
});
saveProfile.addEventListener("click", () => {
  saveProfileState(); profileModal.close();
});

// Theme
(function initTheme(){
  const saved = localStorage.getItem(STORAGE_THEME);
  if (saved === "light") document.body.classList.add("light");
  darkToggle.textContent = document.body.classList.contains("light") ? "🌞" : "🌙";
})();
darkToggle.addEventListener("click", () => {
  document.body.classList.toggle("light");
  localStorage.setItem(STORAGE_THEME, document.body.classList.contains("light") ? "light" : "dark");
  darkToggle.textContent = document.body.classList.contains("light") ? "🌞" : "🌙";
});

// Restore chat
loadChat();
autoGrow();
setStatus(false);

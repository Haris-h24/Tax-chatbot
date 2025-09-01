# main.py
import os, re, json, time
from pathlib import Path
from typing import List, Dict, Any, Optional

from dotenv import load_dotenv
load_dotenv()  # allow .env

# LangChain & Gemini
from langchain_google_genai import GoogleGenerativeAIEmbeddings, ChatGoogleGenerativeAI
from langchain_community.vectorstores import FAISS
from langchain_community.document_loaders import PyPDFLoader, TextLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain.schema import Document
from langchain.prompts import PromptTemplate
from langchain.chains import ConversationalRetrievalChain
from langchain.memory import ConversationBufferMemory

# ---------- Tavily (web fallback) ----------
# pip install -U langchain-tavily tavily-python
try:
    from langchain_tavily import TavilySearchResults  # LangChain tool
except Exception:
    TavilySearchResults = None

try:
    from tavily import TavilyClient  # official client
except Exception:
    TavilyClient = None

# ---------------- Config ----------------
DOCS_DIR = Path("docs")
INDEX_DIR = Path("faiss_index_cli")
LOGS = Path("feedback_cli.jsonl")
PROFILE_PATH = Path("user_profile.json")
DOCS_DIR.mkdir(exist_ok=True)
INDEX_DIR.mkdir(exist_ok=True)

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")

if not GOOGLE_API_KEY or not GOOGLE_API_KEY.startswith("AIza"):
    raise RuntimeError("Set a real GOOGLE_API_KEY (looks like 'AIza...').")

# ---------------- Embeddings + LLM ----------------
emb = GoogleGenerativeAIEmbeddings(model="models/embedding-001")
llm = ChatGoogleGenerativeAI(model="gemini-1.5-pro", temperature=0.1)

# ---------------- User Profile ----------------
DEFAULT_PROFILE = {
    "name": None,
    "role": None,             # 'employee' | 'self-employed' | 'employer' | 'director' | None
    "region": "England/Wales",# or 'Scotland' / 'N. Ireland'
    "tax_year": "2024/25",
    "homeworking_method": None,  # 'simplified' | 'actual' | None
}

def load_profile() -> Dict[str, Any]:
    if PROFILE_PATH.exists():
        try:
            return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return DEFAULT_PROFILE.copy()

def save_profile(p: Dict[str, Any]) -> None:
    PROFILE_PATH.write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding="utf-8")

def profile_to_text(p: Dict[str, Any]) -> str:
    items = [f"{k}: {v}" for k, v in p.items() if v]
    return "\n".join(items) if items else "no saved details"

def interactive_setup(p: Dict[str, Any]) -> Dict[str, Any]:
    print("\n--- Quick profile setup (Enter to skip a field) ---")
    try:
        name = input(f"Your name [{p.get('name') or ''}]: ").strip() or p.get("name")
        role = input("Role (employee / self-employed / employer / director): ").strip().lower() or p.get("role")
        region = input(f"Region [England/Wales | Scotland | N. Ireland] [{p.get('region')}]: ").strip() or p.get("region") or "England/Wales"
        tax_year = input(f"Default tax year [{p.get('tax_year') or '2024/25'}]: ").strip() or p.get("tax_year") or "2024/25"
        hw = input("Homeworking method (simplified / actual) [optional]: ").strip().lower() or p.get("homeworking_method")

        p.update({"name": name, "role": role, "region": region, "tax_year": tax_year, "homeworking_method": hw})
        save_profile(p)
        print("Saved ✅")
        return p
    except KeyboardInterrupt:
        print("\nCancelled.")
        return p

# ---------------- Load / Build Vector Store ----------------
def load_local_docs() -> List[Document]:
    docs: List[Document] = []
    for p in DOCS_DIR.rglob("*.pdf"):
        docs.extend(PyPDFLoader(str(p)).load())
    for p in DOCS_DIR.rglob("*.txt"):
        docs.extend(TextLoader(str(p), autodetect_encoding=True).load())
    return docs

def build_or_load_store() -> FAISS:
    index_file = INDEX_DIR / "index.faiss"
    if index_file.exists():
        return FAISS.load_local(str(INDEX_DIR), emb, allow_dangerous_deserialization=True)
    raw = load_local_docs()
    if not raw:
        return FAISS.from_texts([""], emb)  # empty index; web fallback can still help
    splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=120)
    splits = splitter.split_documents(raw)
    store = FAISS.from_documents(splits, emb)
    store.save_local(str(INDEX_DIR))
    return store

store = build_or_load_store()

# ---------------- Tavily init (+ debug) ----------------
tavily_tool = None
tavily_client = None
if TAVILY_API_KEY:
    if TavilySearchResults is not None:
        tavily_tool = TavilySearchResults(
            k=5,
            include_answer=False,
            max_results=5,
            search_depth="advanced",
            include_domains=["gov.uk", "www.gov.uk", "hmrc.gov.uk", "legislation.gov.uk"],
        )
    if TavilyClient is not None:
        tavily_client = TavilyClient(api_key=TAVILY_API_KEY)

print("Tavily tool active:", bool(tavily_tool))
print("Tavily client active:", bool(tavily_client))

def web_fallback(query: str) -> List[Document]:
    # 1) Try LangChain Tavily tool
    if tavily_tool:
        try:
            results = tavily_tool.invoke({"query": query})
            if results:
                docs = []
                for r in results:
                    url = r.get("url", "")
                    content = r.get("content", "")
                    if url and content:
                        docs.append(Document(page_content=content[:4000], metadata={"source": url}))
                if docs:
                    print("[DEBUG] Tavily (LC tool) returned", len(docs), "docs")
                    return docs
        except Exception as e:
            print("[DEBUG] Tavily tool error:", e)

    # 2) Fallback to official client
    if tavily_client:
        try:
            res = tavily_client.search(
                query=query,
                include_domains=["gov.uk", "www.gov.uk", "hmrc.gov.uk", "legislation.gov.uk"],
                max_results=5,
                search_depth="advanced",
            )
            results = res.get("results", []) if isinstance(res, dict) else []
            docs = []
            for r in results:
                url = r.get("url", "")
                content = r.get("content", "")
                if url and content:
                    docs.append(Document(page_content=content[:4000], metadata={"source": url}))
            if docs:
                print("[DEBUG] Tavily (client) returned", len(docs), "docs")
                return docs
        except Exception as e:
            print("[DEBUG] Tavily client error:", e)

    print("[DEBUG] No Tavily results")
    return []

# ---------------- Prompts & Chains ----------------
RAG_PROMPT = PromptTemplate.from_template("""
You are a careful UK tax assistant. Use the (implicit) USER PROFILE included in the question.
Start with a one-sentence **Direct answer**. Then give up to 4 crisp bullets with practical next steps / amounts.
If relevant, add a short bullet list "Key thresholds/rates".
If uncertain, say you don't know. Finish with: "This is general information, not personal tax advice."

{chat_history}

CONTEXT:
{context}

QUESTION: {question}

Answer:
""")

# Memory (explicit IO keys)
memory = ConversationBufferMemory(
    memory_key="chat_history",
    return_messages=True,
    input_key="question",
    output_key="answer",
)

qa = ConversationalRetrievalChain.from_llm(
    llm=llm,
    retriever=store.as_retriever(search_kwargs={"k": 6}),
    memory=memory,
    return_source_documents=True,
    combine_docs_chain_kwargs={"prompt": RAG_PROMPT},
)

INTENT_PROMPT = PromptTemplate.from_template("""
Classify the user's message. Choose ONE intent:
- "tax_question"
- "calculate"         (they ask to compute tax, e.g., "How much tax on £50k?")
- "deadline"
- "offtopic"

Extract key entities (amounts, tax year, topic: PAYE/CGT/VAT/self-employed).

Return strict JSON:
{{"intent":"...", "entities":{{...}}}}

USER: {user}
""")

def classify_intent(text: str) -> Dict[str, Any]:
    resp = llm.invoke(INTENT_PROMPT.format(user=text))
    s = (resp.content if hasattr(resp, "content") else str(resp))
    s = str(s).strip() if isinstance(s, (str, list)) else s
    try:
        if "```json" in s:
            s = s.split("```json", 1)[1].split("```", 1)[0]
        return json.loads(s)
    except Exception:
        return {"intent": "tax_question", "entities": {}}

# ---------------- Simple Income Tax Calculator (2024/25) ----------------
BANDS_24_25 = [
    (0, 12570, 0.00),
    (12570, 50270, 0.20),
    (50270, 125140, 0.40),
    (125140, float("inf"), 0.45),
]

def calc_income_tax_24_25(income: float) -> Dict[str, Any]:
    taxable = max(0.0, income - 12570)
    due = 0.0
    details = []
    for lo, hi, rate in BANDS_24_25:
        start = max(lo, 12570)
        if hi <= 12570:
            continue
        portion = max(0.0, min(taxable, hi - start))
        due += portion * rate
        if portion > 0:
            details.append({"band": f"{start}-{('∞' if hi==float('inf') else hi)}",
                            "rate": rate, "amount": round(portion,2), "tax": round(portion*rate,2)})
        taxable -= portion
        if taxable <= 0:
            break
    eff = (due / income) * 100 if income > 0 else 0.0
    return {"tax_due": round(due,2), "effective_rate": round(eff,1), "details": details}

# ---------------- Helpers ----------------
def dedupe(urls: List[str]) -> List[str]:
    out, seen = [], set()
    for u in urls:
        if u and u not in seen:
            seen.add(u); out.append(u)
    return out

def answer_with_rag(q: str, profile: Dict[str, Any]) -> Dict[str, Any]:
    # Merge profile into the question so the prompt can see it
    prof_txt = profile_to_text(profile)
    enriched_q = f"{q}\n\n[USER PROFILE]\n{prof_txt}"

    # 1) try local KB (through chain)
    result = qa.invoke({"question": enriched_q})
    answer = result.get("answer", "")
    srcs = [d.metadata.get("source","") for d in result.get("source_documents", []) if d.metadata.get("source")]
    if answer and len(dedupe(srcs)) >= 1:
        print("[DEBUG] Answered from local docs")
        return {"text": answer, "sources": dedupe(srcs)[:8]}

    # 2) trusted web fallback
    web_docs = web_fallback(q)
    if web_docs:
        joined = "\n\n".join(f"[{i+1}] {d.page_content}\nSOURCE: {d.metadata.get('source','')}"
                             for i,d in enumerate(web_docs))
        prompt = PromptTemplate.from_template("""
Use ONLY these web excerpts plus the USER PROFILE to answer.
Start with a one-sentence **Direct answer**, then 3–4 concise bullets with amounts/steps.
Cite with [1], [2], etc. Finish with the standard disclaimer.

USER PROFILE:
{profile}

WEB EXCERPTS:
{web}

Q: {q}
""")
        resp = llm.invoke(prompt.format(web=joined[:12000], q=q, profile=prof_txt))
        text = str(resp.content)
        return {"text": text, "sources": [d.metadata.get("source","") for d in web_docs][:8]}

    # 3) nothing reliable found
    print("[DEBUG] No local docs and no Tavily results")
    fallback = ("I don't have enough reliable information to answer that confidently. "
                "Try rephrasing or ask about a specific UK tax topic (CGT, PAYE, self-employed expenses, VAT). "
                "This is general information, not personal tax advice.")
    return {"text": fallback, "sources": []}

def log_feedback(question: str, answer: str, helpful: bool, notes: Optional[str] = None):
    rec = {"ts": int(time.time()), "question": question, "answer": answer, "helpful": helpful, "notes": notes}
    with LOGS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")

def learn_from_feedback(store: FAISS):
    """Rebuild index and add all approved Q/A from feedback."""
    print("Rebuilding index with docs + approved feedback…")
    # rebuild from docs
    new_store = build_or_load_store()
    # add approved Q/A
    if LOGS.exists():
        try:
            with LOGS.open(encoding="utf-8") as f:
                lines = [json.loads(x) for x in f if x.strip()]
            approved = [x for x in lines if x.get("helpful")]
            if approved:
                texts = [f"Q: {x['question']}\nA: {x['answer']}" for x in approved]
                new_store.add_texts(texts, metadatas=[{"source": "feedback:approved"}]*len(texts))
                new_store.save_local(str(INDEX_DIR))
                print(f"Added {len(approved)} approved Q/A to the index.")
        except Exception as e:
            print("Learn error:", e)
    return new_store

# ---------------- CLI Loop ----------------
def main():
    profile = load_profile()
    print("UK Tax Assistant (CLI) — type 'exit' to quit.")
    print("Docs folder:", DOCS_DIR.resolve())
    print("Commands: /setup  /profile  /learn  /help")

    global store  # if we rebuild later
    while True:
        try:
            q = input("\nYou: ").strip()
            if not q:
                continue
            if q.lower() in {"exit", "quit"}:
                print("Bye!")
                break

            # ----- Commands -----
            if q.startswith("/setup"):
                profile = interactive_setup(profile)
                continue
            if q.startswith("/profile"):
                print("\nCurrent profile:")
                print(profile_to_text(profile) or "(empty)")
                continue
            if q.startswith("/learn"):
                store = learn_from_feedback(store)
                # refresh retriever in chain
                qa.retriever = store.as_retriever(search_kwargs={"k": 6})
                print("Learned ✅")
                continue
            if q.startswith("/help"):
                print("Commands: /setup (create/update profile), /profile (show), /learn (rebuild index), /help")
                continue

            # ----- Intent routing -----
            intent = classify_intent(q).get("intent", "tax_question")

            if intent == "calculate":
                m = re.search(r"([\£]?\s*\d[\d,\.]*)", q)
                income = float(m.group(1).replace("£","").replace(",","")) if m else 0.0
                calc = calc_income_tax_24_25(income)
                text = (f"Direct answer: income tax on £{income:,.2f} for {profile.get('region','England/Wales')} "
                        f"in 2024/25 is ~£{calc['tax_due']:,.2f} (effective {calc['effective_rate']:.1f}%).\n"
                        f"- Assumes standard Personal Allowance (£12,570) and no adjustments\n"
                        f"- Excludes National Insurance, student loans, benefits-in-kind\n"
                        f"- Rates: 20% basic, 40% higher, 45% additional (England/Wales)\n"
                        f"This is general information, not personal tax advice.\n"
                        f"Source: https://www.gov.uk/income-tax-rates")
                print(f"\nBot: {text}")
                log_feedback(q, text, True)
                continue

            # default: RAG answer (profile-aware)
            out = answer_with_rag(q, profile)
            print("\nBot:", out["text"])
            if out["sources"]:
                print("Sources:")
                for s in dedupe(out["sources"]):
                    print(" •", s)

            # Feedback → learn immediately on positive
            thumbs = input("Helpful? [y/N] ").strip().lower()
            if thumbs in {"y", "yes"}:
                log_feedback(q, out["text"], True)
                try:
                    store.add_texts([f"Q: {q}\nA: {out['text']}"], metadatas=[{"source": "feedback:approved"}])
                    store.save_local(str(INDEX_DIR))
                    print("Thanks! Learned this Q/A for next time.")
                except Exception as e:
                    print("Could not index feedback now:", e)
            elif thumbs in {"n", "no"}:
                note = input("What was wrong? (optional) ").strip()
                log_feedback(q, out["text"], False, note or None)

        except KeyboardInterrupt:
            print("\nBye!")
            break
        except Exception as e:
            print(f"\nBot: Sorry, something went wrong: {e}")

if __name__ == "__main__":
    main()

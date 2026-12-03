// Writes the PLACEHOLDER fixtures under public/samples/.
//
// Everything this script emits is hand-written specimen data in the exact shapes of SPEC.md §6/§7.
// None of it is RBI text and none of the numbers are measurements. Each file carries
// `_placeholder: true` and the UI overprints SPECIMEN on anything drawn from it.
// Replace the output with real recordings once the backend runs (see README, "Sample-data mode").
//
//   node scripts/make-samples.mjs

import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const OUT = join(dirname(fileURLToPath(import.meta.url)), "..", "public", "samples");
const NOTE =
  "PLACEHOLDER fixture written by web/scripts/make-samples.mjs. Not RBI text, not a measurement. Replace with a real recording.";
const TAG = "[Specimen text, not RBI wording.] ";

function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const round = (n, d = 4) => Number(n.toFixed(d));

function write(path, data) {
  const file = join(OUT, path);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, JSON.stringify(data, null, 1) + "\n");
}

/* ------------------------------------------------------------ documents */

const DOCS = [
  {
    id: "md-specimen-a", source_type: "master_direction", rbi_id: "SPECIMEN-A", department: "Department of Regulation",
    title: "Specimen Master Direction A: Customer due diligence", reference_no: "SPECIMEN/A/2024", issued_on: "2024-02-12",
    chunks: [
      [["Chapter I: Preliminary", "3. Definitions"], "A customer is a person who opens an account with a regulated entity or on whose behalf an account is operated. A beneficial owner is the natural person who ultimately owns or controls the customer."],
      [["Chapter IV: Risk management", "12. Risk categorisation"], "Every regulated entity shall sort its customers into low, medium and high risk categories on the basis of its own assessment, and shall review that categorisation at least once in six months."],
      [["Chapter VI: Ongoing due diligence", "38. Periodic updation"], "Periodic updation of customer identification records shall be carried out at least once in every two years for high risk customers, once in every eight years for medium risk customers and once in every ten years for low risk customers, counted from the date the account was opened or last updated."],
      [["Chapter VI: Ongoing due diligence", "39. No change in information"], "Where the customer's information has not changed, a self-declaration to that effect obtained through a registered email address, registered mobile number or digital channel is sufficient for periodic updation."],
    ],
  },
  {
    id: "md-specimen-b", source_type: "master_direction", rbi_id: "SPECIMEN-B", department: "Department of Regulation",
    title: "Specimen Master Direction B: Interest rate on deposits", reference_no: "SPECIMEN/B/2023", issued_on: "2023-08-01",
    chunks: [
      [["Chapter I: Preliminary", "2. Definitions"], "A term deposit is an interest bearing deposit received by a bank for a fixed period. It includes recurring deposits, cumulative deposits and annuity deposits."],
      [["Chapter II: Term deposits", "5. Tenor"], "The minimum tenor of a term deposit shall be seven days. A bank may, at its discretion, decline to accept a term deposit for a period longer than ten years."],
      [["Chapter II: Term deposits", "7. Premature withdrawal"], "A bank shall allow premature withdrawal of a term deposit on request and may charge a penalty that it has disclosed to the depositor at the time the deposit was accepted."],
      [["Chapter III: Savings deposits", "9. Interest calculation"], "Interest on a domestic savings deposit shall be calculated on a daily product basis and credited at quarterly or shorter intervals."],
    ],
  },
  {
    id: "mc-specimen-c", source_type: "master_circular", rbi_id: "SPECIMEN-C", department: "Financial Inclusion and Development Department",
    title: "Specimen Master Circular C: Lending to priority sectors", reference_no: "SPECIMEN/C/2024", issued_on: "2024-07-01",
    chunks: [
      [["Part A: Targets", "4. Overall target"], "Domestic commercial banks shall lend forty per cent of adjusted net bank credit to the priority sectors listed in this circular."],
      [["Part B: Categories", "8. Small enterprises"], "Loans to micro, small and medium enterprises engaged in manufacturing or services qualify under this category without a ceiling on the loan amount."],
      [["Part B: Categories", "11. Housing"], "A loan to an individual for the purchase of a dwelling unit qualifies up to the ceiling set for the centre in which the unit is located."],
      [["Part C: Monitoring", "15. Shortfall"], "A bank that falls short of its target shall contribute the shortfall to the funds named by the regulator at the rate announced for that year."],
    ],
  },
  {
    id: "nt-specimen-d", source_type: "notification", rbi_id: "SPECIMEN-D", department: "Department of Regulation",
    title: "Specimen Notification D: Digital lending", reference_no: "SPECIMEN/D/2022", issued_on: "2022-09-02",
    chunks: [
      [["2. Disbursal and repayment"], "Loan disbursals and repayments shall move only between the bank accounts of the borrower and the regulated entity, without passing through a pool account of a lending service provider."],
      [["3. Fees"], "Fees payable to a lending service provider shall be paid by the regulated entity and shall not be charged to the borrower."],
      [["5. Cooling-off period"], "A borrower shall be given a cooling-off period, set by the board of the regulated entity, during which the loan can be exited by paying the principal and the proportionate cost without any penalty."],
      [["7. Key fact statement"], "A key fact statement in a standard format shall be given to the borrower before the loan contract is executed."],
    ],
  },
  {
    id: "faq-specimen-e", source_type: "faq", rbi_id: "SPECIMEN-E", department: "Department of Payment and Settlement Systems",
    title: "Specimen FAQ E: Credit and debit cards", reference_no: null, issued_on: "2023-04-21",
    chunks: [
      [["Q4. Can a card be issued without being asked for?"], "No. An unsolicited card shall not be issued. If one is issued and activated without consent, the issuer reverses the charges and pays a penalty to the recipient."],
      [["Q9. How long does closing a card take?"], "A request to close a credit card shall be honoured within seven working days, provided all dues have been paid by the cardholder."],
      [["Q12. What is the liability for a lost card?"], "Once the loss is reported to the issuer, the cardholder is not liable for any transaction made on the card after that report."],
      [["Q15. Can the billing cycle be changed?"], "A cardholder shall be given a one-time option to change the billing cycle of a credit card."],
    ],
  },
  {
    id: "md-specimen-f", source_type: "master_direction", rbi_id: "SPECIMEN-F", department: "Department of Supervision",
    title: "Specimen Master Direction F: Non-banking financial companies", reference_no: "SPECIMEN/F/2023", issued_on: "2023-10-19",
    chunks: [
      [["Chapter II: Layers", "6. Classification"], "Non-banking financial companies are placed in a base, middle, upper or top layer according to their size, activity and perceived riskiness."],
      [["Chapter III: Capital", "14. Net owned fund"], "A company shall hold the minimum net owned fund laid down for its layer before it commences business."],
      [["Chapter V: Customer identification", "27. Updating records"], "A company shall keep the identification records of its customers up to date and shall apply the same periodicity as is laid down for banks."],
      [["Chapter VII: Governance", "33. Board committees"], "A company in the middle layer or above shall constitute an audit committee and a risk management committee of the board."],
    ],
  },
];

let nextId = 101;
const CHUNKS = [];
for (const d of DOCS) {
  d.url = "https://www.rbi.org.in/";
  d.pdf_url = null;
  d.fetched_at = "2026-01-01T00:00:00Z";
  d.n_chunks = d.chunks.length;
  d.chunks = d.chunks.map(([heading_path, text], ordinal) => {
    const c = { id: nextId++, document_id: d.id, ordinal, heading_path, text: TAG + text, doc: d };
    CHUNKS.push(c);
    return c;
  });
}
const byId = new Map(CHUNKS.map((c) => [c.id, c]));
const meta = (d) => {
  const m = { ...d };
  delete m.chunks;
  return m;
};

write("health.json", {
  _placeholder: true, _note: NOTE,
  status: "sample", version: "0.0.0-specimen", documents: DOCS.length, chunks: CHUNKS.length,
  models: { embedding: "BAAI/bge-small-en-v1.5", reranker: "Xenova/ms-marco-MiniLM-L-6-v2", llm: "specimen-llm" },
  index_built_at: "2026-01-01T00:00:00Z",
});

write("documents.json", { _placeholder: true, _note: NOTE, total: DOCS.length, items: DOCS.map(meta) });
for (const d of DOCS) {
  write(`documents/${d.id}.json`, {
    _placeholder: true, _note: NOTE, ...meta(d),
    chunks: d.chunks.map(({ id, ordinal, heading_path, text }) => ({ id, ordinal, heading_path, text })),
  });
}
for (const c of CHUNKS) {
  const sib = c.doc.chunks;
  write(`chunks/${c.id}.json`, {
    _placeholder: true, _note: NOTE,
    id: c.id, document_id: c.document_id, ordinal: c.ordinal, heading_path: c.heading_path, section_no: null, text: c.text,
    document: meta(c.doc), prev: sib[c.ordinal - 1]?.text ?? null, next: sib[c.ordinal + 1]?.text ?? null,
  });
}

const count = (key) => {
  const o = {};
  for (const d of DOCS) o[key(d)] = (o[key(d)] ?? 0) + 1;
  return o;
};
write("corpus_stats.json", {
  _placeholder: true, _note: NOTE,
  documents: DOCS.length, chunks: CHUNKS.length,
  by_type: count((d) => d.source_type), by_year: count((d) => d.issued_on.slice(0, 4)), by_department: count((d) => d.department),
  token_histogram: [
    { from: 0, to: 40, count: 9 },
    { from: 40, to: 80, count: 13 },
    { from: 80, to: 120, count: 2 },
  ],
  generated_at: "2026-01-01T00:00:00Z",
});

/* ------------------------------------------------------- ask recordings */

// strengths: chunk id -> [bm25, dense, rerank]; everything else gets seeded noise.
const QUESTIONS = [
  {
    slug: "kyc-periodic-update",
    question: "How often must a bank update KYC for a high-risk customer?",
    strengths: { 103: [0.52, 0.86, 0.97], 102: [0.9, 0.8, 0.71], 104: [0.6, 0.74, 0.66], 123: [0.95, 0.62, 0.58], 101: [0.7, 0.9, 0.3] },
    answer: [
      { text: "High-risk customers must have their identification records updated **at least once every two years**. Medium-risk customers are on an eight-year cycle and low-risk customers on a ten-year cycle, counted from account opening or the last update", chunk: 103, quote: "at least once in every two years for high risk customers, once in every eight years for medium risk customers and once in every ten years for low risk customers" },
      { text: "The risk category itself is the bank's own assessment and is reviewed at least once in six months", chunk: 102, quote: "shall review that categorisation at least once in six months" },
      { text: "If nothing has changed, a self-declaration through a registered channel is enough", chunk: 104, quote: "a self-declaration to that effect obtained through a registered email address, registered mobile number or digital channel is sufficient" },
    ],
  },
  {
    slug: "term-deposit-minimum-tenor",
    question: "What is the minimum tenor of a term deposit?",
    strengths: { 106: [0.98, 0.42, 0.96], 105: [0.8, 0.9, 0.62], 107: [0.7, 0.84, 0.4], 108: [0.3, 0.8, 0.2], 118: [0.55, 0.7, 0.15] },
    answer: [
      { text: "The minimum tenor of a term deposit is **seven days**", chunk: 106, quote: "The minimum tenor of a term deposit shall be seven days" },
      { text: "A term deposit is an interest-bearing deposit taken for a fixed period, and the definition covers recurring, cumulative and annuity deposits", chunk: 105, quote: "It includes recurring deposits, cumulative deposits and annuity deposits" },
    ],
  },
  {
    slug: "crypto-holding-limit",
    question: "What is the limit on cryptocurrency holdings for an individual?",
    abstains: true,
    strengths: { 111: [0.4, 0.5, 0.09], 114: [0.45, 0.4, 0.07], 121: [0.35, 0.45, 0.05] },
    answer: [],
  },
];

const ALL_CONFIGS = ["hybrid_rerank", "hybrid", "dense", "bm25"];
const lite = (c, score, rank) => ({ chunk_id: c.id, document_id: c.document_id, title: c.doc.title, heading_path: c.heading_path, score: round(score), rank });

function retrieve(q, qi) {
  const r = rng(977 + qi * 31);
  const raw = CHUNKS.map((c) => {
    const s = q.strengths[c.id];
    return { c, bm25: s ? s[0] : r() * 0.5, dense: s ? s[1] : r() * 0.6, rerank: s ? s[2] : r() * 0.12 };
  });
  const arm = (key, scale, offset) =>
    [...raw].sort((a, b) => b[key] - a[key]).slice(0, 20).map((x, i) => ({ ...x, rank: i + 1, score: x[key] * scale + offset }));
  const bm25 = arm("bm25", 18, 2);
  const dense = arm("dense", 0.35, 0.5);
  const rrf = new Map();
  for (const list of [bm25, dense]) for (const x of list) rrf.set(x.c.id, (rrf.get(x.c.id) ?? 0) + 1 / (60 + x.rank));
  const fused = [...rrf.entries()].sort((a, b) => b[1] - a[1]).slice(0, 20).map(([id, score], i) => ({ c: byId.get(id), rank: i + 1, score, rerank: raw.find((x) => x.c.id === id).rerank }));
  const reranked = [...fused].sort((a, b) => b.rerank - a.rerank).map((x, i) => ({ c: x.c, rank: i + 1, score: x.rerank }));
  return { bm25, dense, fused, reranked };
}

const STAGES_FOR = { dense: ["dense"], bm25: ["bm25"], hybrid: ["bm25", "dense", "fused"], hybrid_rerank: ["bm25", "dense", "fused", "reranked"] };
const STAGE_MS = { bm25: 14, dense: 38, fused: 1, reranked: 242 };

QUESTIONS.forEach((q, qi) => {
  const lists = retrieve(q, qi);
  for (const config of ALL_CONFIGS) {
    const stages = STAGES_FOR[config];
    const events = [];
    let t = 60;
    for (const name of stages) {
      t += STAGE_MS[name];
      events.push({ t_ms: t, event: "stage", data: { name, hits: lists[name].map((x) => lite(x.c, x.score, x.rank)), ms: STAGE_MS[name] } });
    }
    const final = lists[stages[stages.length - 1]];
    // top 8, at most 3 chunks per document
    const perDoc = {};
    const context = [];
    for (const x of final) {
      perDoc[x.c.document_id] = (perDoc[x.c.document_id] ?? 0) + 1;
      if (perDoc[x.c.document_id] <= 3) context.push(x);
      if (context.length === 8) break;
    }
    const hits = context.map((x, i) => ({
      ...lite(x.c, x.score, i + 1),
      source_type: x.c.doc.source_type, department: x.c.doc.department, issued_on: x.c.doc.issued_on, url: x.c.doc.url, text: x.c.text,
      ranks: Object.fromEntries(stages.map((s) => [s, lists[s].find((y) => y.c.id === x.c.id)?.rank]).filter(([, v]) => v != null)),
    }));
    t += 20;
    events.push({ t_ms: t, event: "context", data: { chunks: hits } });

    const inContext = new Set(context.map((x) => x.c.id));
    const kept = q.answer.filter((s) => inContext.has(s.chunk));
    // The first sentence carries the answer. Without its chunk there is nothing to say.
    const answerable = q.answer.length > 0 && inContext.has(q.answer[0].chunk);
    const topRerank = lists.reranked[0].score;
    let abstain_reason = null;
    if (!q.answer.length) abstain_reason = config === "hybrid_rerank" && topRerank < 0.2 ? "low_retrieval_confidence" : "not_answerable";
    else if (!answerable) abstain_reason = "not_answerable";

    const citations = [];
    let md = "";
    if (!abstain_reason) {
      md = kept
        .map((s, i) => {
          const c = byId.get(s.chunk);
          citations.push({ marker: i + 1, chunk_id: c.id, document_id: c.document_id, title: c.doc.title, heading_path: c.heading_path, quote: s.quote, url: c.doc.url, issued_on: c.doc.issued_on });
          return `${s.text} [${i + 1}].`;
        })
        .join(" ");
      md = `[Specimen answer.] ${md}`;
      const words = md.split(/(?<=\s)/);
      t += 520;
      for (let i = 0; i < words.length; i += 3) {
        t += 55;
        events.push({ t_ms: t, event: "token", data: { text: words.slice(i, i + 3).join("") } });
      }
    } else {
      t += 380;
    }
    const sum = (names) => names.filter((n) => stages.includes(n)).reduce((a, n) => a + STAGE_MS[n], 0);
    const generate = t - 80 - sum(["bm25", "dense", "fused", "reranked"]);
    t += 40;
    events.push({
      t_ms: t, event: "final",
      data: {
        question: q.question, config, abstained: Boolean(abstain_reason), abstain_reason,
        answer_markdown: abstain_reason ? "" : md, citations, context_chunk_ids: hits.map((h) => h.chunk_id),
        timings_ms: { bm25: stages.includes("bm25") ? 14 : 0, dense: stages.includes("dense") ? 38 : 0, fuse: stages.includes("fused") ? 1 : 0, rerank: stages.includes("reranked") ? 242 : 0, generate, total: t },
        model: "specimen-llm", usage: { input_tokens: abstain_reason ? 0 : 2100 + qi * 37, output_tokens: abstain_reason ? 0 : Math.round(md.length / 4) },
      },
    });
    write(`ask/${q.slug}.${config}.json`, { _placeholder: true, _note: NOTE, question: q.question, config, events });
  }
});
write("ask/index.json", {
  _placeholder: true, _note: NOTE,
  questions: QUESTIONS.map((q) => ({ slug: q.slug, question: q.question, configs: ALL_CONFIGS, abstains: Boolean(q.abstains) })),
});

/* ------------------------------------------------------------- eval run */

const TYPES = ["factual", "numeric", "procedural", "definition", "multi_passage", "unanswerable"];
const STEMS = {
  factual: ["Which entity pays the fee of a lending service provider?", "Who bears the loss after a lost card is reported?", "Which companies must form an audit committee?", "Where must loan repayments be credited?"],
  numeric: ["How many days does a card issuer have to close a card?", "What share of bank credit goes to priority sectors?", "How often is a customer's risk category reviewed?", "What is the longest term deposit a bank need accept?"],
  procedural: ["How does a customer confirm that their details are unchanged?", "What happens when a bank misses its lending target?", "How is interest on a savings deposit computed?", "How can a borrower exit a digital loan early?"],
  definition: ["What is a beneficial owner?", "What counts as a term deposit?", "What are the layers for finance companies?", "What is a key fact statement?"],
  multi_passage: ["Do finance companies follow the banks' record update cycle, and what is it?", "What can a bank charge on early withdrawal, and what is the shortest deposit?", "What must a borrower receive before and after signing a digital loan?", "Which loans count as priority sector for homes and small firms?"],
  unanswerable: ["What is the cap on gold loans per borrower?", "Which wallets may hold foreign currency?", "What is the penalty rate for late tax filing?", "How many branches must a new bank open?"],
};
// Probability mass of the gold passage's rank per config: [rank1, 2-3, 4-5, 6-10, miss]
const QUALITY = { dense: [0.34, 0.2, 0.12, 0.14, 0.2], bm25: [0.3, 0.2, 0.12, 0.16, 0.22], hybrid: [0.46, 0.22, 0.12, 0.1, 0.1], hybrid_rerank: [0.66, 0.18, 0.06, 0.05, 0.05] };
const CONFIGS = ["dense", "bm25", "hybrid", "hybrid_rerank"];
// Like the real harness, answers are generated for the baseline and the full pipeline only.
const ANSWER_CONFIGS = ["dense", "hybrid_rerank"];

function drawRank(r, w) {
  let u = r();
  const bands = [[1, 1], [2, 3], [4, 5], [6, 10]];
  for (let i = 0; i < 4; i++) {
    if (u < w[i]) return bands[i][0] + Math.floor(r() * (bands[i][1] - bands[i][0] + 1));
    u -= w[i];
  }
  return null;
}

const er = rng(20260101);
const per_question = [];
let qn = 0;
for (const type of TYPES) {
  STEMS[type].forEach((question) => {
    qn++;
    const gold = type === "unanswerable" ? [] : type === "multi_passage" ? [101 + Math.floor(er() * 24), 101 + Math.floor(er() * 24)] : [101 + Math.floor(er() * 24)];
    const per_config = {};
    for (const cfg of CONFIGS) {
      const used = new Set();
      const ranks = gold.map(() => {
        let k = drawRank(er, QUALITY[cfg]);
        while (k != null && used.has(k)) k = k < 10 ? k + 1 : null;
        if (k != null) used.add(k);
        return k;
      });
      const pool = CHUNKS.map((c) => c.id).filter((id) => !gold.includes(id)).sort(() => er() - 0.5);
      const retrieved = [];
      for (let rank = 1; rank <= 10; rank++) {
        const gi = ranks.indexOf(rank);
        const id = gi >= 0 ? gold[gi] : pool.pop();
        retrieved.push({ chunk_id: id, document_id: byId.get(id).document_id, rank, score: round(0.95 - rank * 0.07 + er() * 0.04, 3), relevant: gi >= 0 });
      }
      const found = ranks.filter((k) => k != null);
      const best = found.length ? Math.min(...found) : null;
      const unans = type === "unanswerable";
      const abstained = unans ? er() < (cfg === "hybrid_rerank" ? 0.8 : 0.5) : best == null || best > 8 ? er() < 0.6 : er() < 0.04;
      per_config[cfg] = {
        ranks_of_gold: ranks,
        recall_at_5: gold.length ? round(ranks.filter((k) => k != null && k <= 5).length / gold.length) : 0,
        rr: best ? round(1 / best) : 0,
        retrieved,
        answer: ANSWER_CONFIGS.includes(cfg)
          ? { abstained, llm_abstained: abstained, abstain_reason: abstained ? "not_answerable" : null, answer_markdown: abstained ? "" : "[Specimen answer text.] [1]", citations: abstained ? [] : [{ marker: 1, chunk_id: retrieved[0].chunk_id, verified: true, relevant: retrieved[0].relevant }], context_chunk_ids: retrieved.slice(0, 8).map((x) => x.chunk_id), model: "specimen-llm" }
          : undefined,
        faithfulness: !ANSWER_CONFIGS.includes(cfg) || abstained ? null : round(Math.min(1, 0.62 + er() * 0.4 + (best && best <= 3 ? 0.05 : -0.1)), 3),
        abstained: ANSWER_CONFIGS.includes(cfg) ? abstained : undefined,
      };
    }
    per_question.push({ id: `q${String(qn).padStart(3, "0")}`, type, question, per_config });
  });
}

function boot(values, seed) {
  const r = rng(seed);
  const n = values.length;
  const mean = (xs) => xs.reduce((a, b) => a + b, 0) / (xs.length || 1);
  const means = [];
  for (let b = 0; b < 400; b++) means.push(mean(Array.from({ length: n }, () => values[Math.floor(r() * n)])));
  means.sort((a, b) => a - b);
  return { value: round(mean(values)), ci_low: round(means[10]), ci_high: round(means[389]), n };
}

const answerable = per_question.filter((q) => q.type !== "unanswerable");
const configs = {};
CONFIGS.forEach((cfg, ci) => {
  const pc = (q) => q.per_config[cfg];
  const recallAt = (k) => answerable.map((q) => pc(q).ranks_of_gold.filter((x) => x != null && x <= k).length / pc(q).ranks_of_gold.length);
  const ndcg = answerable.map((q) => {
    const ranks = pc(q).ranks_of_gold;
    const dcg = ranks.reduce((a, k) => a + (k != null ? 1 / Math.log2(k + 1) : 0), 0);
    const ideal = ranks.reduce((a, _k, i) => a + 1 / Math.log2(i + 2), 0);
    return dcg / ideal;
  });
  const faith = answerable.map((q) => pc(q).faithfulness).filter((v) => v != null);
  const refused = per_question.filter((q) => pc(q).abstained);
  const unans = per_question.filter((q) => q.type === "unanswerable");
  const p50 = { dense: 41, bm25: 16, hybrid: 58, hybrid_rerank: 304 }[cfg];
  configs[cfg] = {
    retrieval: {
      recall_at_1: boot(recallAt(1), 11 + ci), recall_at_5: boot(recallAt(5), 21 + ci), recall_at_10: boot(recallAt(10), 31 + ci),
      hit_at_5: boot(answerable.map((q) => (pc(q).ranks_of_gold.some((x) => x != null && x <= 5) ? 1 : 0)), 41 + ci),
      mrr_at_10: boot(answerable.map((q) => pc(q).rr), 51 + ci), ndcg_at_10: boot(ndcg, 61 + ci),
    },
    ...(ANSWER_CONFIGS.includes(cfg)
      ? {
          answers: {
            n: per_question.length,
            faithfulness: boot(faith, 71 + ci),
            citation_precision: boot(faith.map((v) => Math.min(1, v + 0.04)), 81 + ci),
            answer_correctness: boot(answerable.map((q) => (pc(q).abstained ? 0 : pc(q).rr >= 0.2 ? 1 : 0.5)), 91 + ci),
            abstention: (() => {
              const tp = refused.filter((q) => q.type === "unanswerable").length;
              const fp = refused.length - tp;
              const fn = unans.length - tp;
              const tn = answerable.length - fp;
              return { precision: refused.length ? round(tp / refused.length) : null, recall: round(tp / unans.length), false_abstention_rate: round(fp / answerable.length), tp, fp, fn, tn, precision_ci: null, recall_ci: null };
            })(),
            abstention_rate_answerable: round(answerable.filter((q) => pc(q).abstained).length / answerable.length),
          },
        }
      : {}),
    latency_ms: { p50, p95: Math.round(p50 * 1.9), n: per_question.length },
  };
});

// Paired bootstrap of mean(b - a) per metric and config pair, as the harness writes it.
const PER_Q = {
  recall_at_5: (q, c) => q.per_config[c].recall_at_5,
  mrr_at_10: (q, c) => q.per_config[c].rr,
  recall_at_1: (q, c) => q.per_config[c].ranks_of_gold.filter((x) => x === 1).length / q.per_config[c].ranks_of_gold.length,
  recall_at_10: (q, c) => q.per_config[c].ranks_of_gold.filter((x) => x != null).length / q.per_config[c].ranks_of_gold.length,
  hit_at_5: (q, c) => (q.per_config[c].ranks_of_gold.some((x) => x != null && x <= 5) ? 1 : 0),
};
const comparisons = [];
let cseed = 500;
for (const metric of Object.keys(PER_Q)) {
  for (let i = 0; i < CONFIGS.length; i++) {
    for (let j = i + 1; j < CONFIGS.length; j++) {
      const a = CONFIGS[i];
      const b = CONFIGS[j];
      const diffs = answerable.map((q) => PER_Q[metric](q, b) - PER_Q[metric](q, a));
      const r = rng(cseed++);
      const n = diffs.length;
      const mean = (xs) => xs.reduce((x, y) => x + y, 0) / xs.length;
      const means = [];
      for (let k = 0; k < 800; k++) means.push(mean(Array.from({ length: n }, () => diffs[Math.floor(r() * n)])));
      means.sort((x, y) => x - y);
      const lo = means[20];
      const hi = means[779];
      const tail = Math.min(means.filter((m) => m <= 0).length, means.filter((m) => m >= 0).length) / means.length;
      comparisons.push({ metric, a, b, diff: round(mean(diffs)), ci_low: round(lo), ci_high: round(hi), p_value: round(Math.min(1, 2 * tail), 4), n, significant: lo > 0 || hi < 0 });
    }
  }
}

const run = {
  _placeholder: true, _note: NOTE,
  schema_version: 1, id: "specimen-run-0001", created_at: "2026-01-01T00:00:00Z", label: "specimen",
  // Same flag the harness sets on its offline demo: this is sample data, never a result.
  fake: true, status: "complete", status_reason: null, git_sha: "0000000", mode: "answers",
  corpus: { documents: DOCS.length, chunks: CHUNKS.length },
  models: { embedding: "BAAI/bge-small-en-v1.5", reranker: "Xenova/ms-marco-MiniLM-L-6-v2", llm: "specimen-llm", judge: "specimen-llm" },
  golden: { version: "specimen", n: per_question.length, n_answerable: answerable.length, by_type: Object.fromEntries(TYPES.map((t) => [t, STEMS[t].length])) },
  settings: { top_k: 10, match_threshold: 0.6, bootstrap: { resamples: 400, seed: 0 }, answer_configs: ANSWER_CONFIGS },
  configs, comparisons,
  calibration: {
    abstain_threshold: 0.2, rule: "largest threshold with false-abstention rate <= 10%",
    curve: [0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5].map((threshold, i) => ({ threshold, precision: round(Math.max(0.35, 0.98 - i * 0.085), 3), recall: round(Math.min(1, 0.3 + i * 0.11), 3), false_abstention_rate: round(Math.min(0.6, i * i * 0.012), 3) })),
  },
  judge_usage: { calls: 0, cache_hits: 0, retries: 0, input_tokens: 0, output_tokens: 0 },
  per_question,
};

rmSync(join(OUT, "evals"), { recursive: true, force: true });
write("evals/latest.json", run);
write(`evals/runs/${run.id}.json`, run);
write("evals/runs.json", [{ id: run.id, created_at: run.created_at, label: run.label, n_questions: per_question.length, configs: CONFIGS, fake: true, headline: false }]);

console.log(`Wrote placeholder samples to ${OUT}`);

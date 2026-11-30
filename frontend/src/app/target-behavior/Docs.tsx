"use client";

// ⑥ 데이터 기반 의사결정, ⑧ 추가지원신청서, ⑨ 의료협력 모니터링 자료, ⑩ 다음 학년도 인수인계 자료.
// 따로 시트 칸을 만들지 않고 BIP 행의 ProgressReport JSON 안(decision·medical·support·handover)에 함께 저장한다.
import React, { useEffect, useMemo, useState } from "react";
import axios from "axios";
import { API_BASE_URL } from "../constants";
import MeetingNotesSection from "./MeetingNotes";
import { Bip, StudentHead, SentencePicker, BankArea, parseJson, splitNumbered, today, kDate, Inp, Area, Sel, DateRange, SectionSheet, sheetBox, HandoverCharts, HandoverChartData, TierMonth, planInfo, outcomeOf, planFidelity } from "./shared";
import {
    PROFILE_BANK, PROFILE_FLAGS, PROFILE_FLAG_SENTENCES,
    CHECKLIST_DOMAINS, CHECKLIST_SENTENCE_BANK, getOptionRelation, itemKey,
    BankGroup, ChecklistDomain,
} from "./profileBank";
import { DOC_BANK } from "./docBank";
import { buildProfileDraft } from "./profileDraft";
import { AIBox, ApplyMode, AutoArea, card, dOf, err, fetchBehaviorSummaries, mergeInto, openPrint } from "./Steps";

type Log = Record<string, any>;

function useStore(bip: Bip, setBip: (b: Bip) => void, key: string) {
    const pr = parseJson<any>(bip.ProgressReport, {});
    const cur: Record<string, string> = pr[key] || {};
    const set = (patch: Record<string, string>) => setBip({ ...bip, ProgressReport: JSON.stringify({ ...pr, [key]: { ...cur, ...patch } }) });
    return { cur, set };
}

const addDays = (iso: string, n: number) => { const d = new Date(iso + "T00:00:00Z"); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
const EXTEND_WEEKS = 4;  // 의사결정 '유지' 때 기본 연장 기간

// 위기행동 기록·표적행동 요약을 글로 만든다(의사결정·의뢰서 공통 근거).
function dataSummary(logs: Log[], behaviors: any[], planStart: string) {
    const ds = logs.map(dOf).filter(Boolean);
    const t = today(), r8 = addDays(t, -56), r16 = addDays(t, -112);
    const recent = ds.filter(d => d > r8).length, before = ds.filter(d => d > r16 && d <= r8).length;
    const lines = [`- 위기행동 기록: 전체 ${ds.length}건, 최근 8주 ${recent}건(직전 8주 ${before}건)`];
    behaviors.filter(b => b.Status !== "삭제").forEach(b => lines.push(`- [${b.Type}] ${b.Definition} — ${b.MeasurementType} 기록${b.Baseline ? `, 기저선 ${b.Baseline}` : ""}`));
    if (planStart) lines.push(`- 중재 시작: ${kDate(planStart)}`);
    return lines.join("\n");
}

// ⑥ 데이터 기반 의사결정 ─────────────────────────────────
// 계획 결정 하나 + 추가 조치(여러 개). Tier 하향·상향은 Tier3관리에서 정한다(2026-11-28).
const CHOICES = ["종결(목표 달성)", "일반화(다른 장소·사람으로 넓힘)", "유지(기간 연장)", "수정(계획 바꿈)"];
const EXTRAS: [string, string][] = [["추가 지원 신청", "support"], ["의료협력", "medical"]];

export function DecisionStep({ head, bip, setBip, save, logs, behaviors, goStep }: {
    head: StudentHead; bip: Bip; setBip: (b: Bip) => void; save: (b: Bip) => Promise<void>; logs: Log[]; behaviors: any[]; goStep: (k: string) => void;
}) {
    const { cur, set } = useStore(bip, setBip, "decision");
    const [ai, setAi] = useState({ loading: false, text: "" });
    const info = planInfo(bip);
    const planEnd = bip.PlanEnd && bip.PlanEnd < today() ? bip.PlanEnd : today();  // 이 계획 기간 자료로 판단한다
    const fid = planFidelity(bip, bip.PlanStart, planEnd);
    // 출결·기록 확인: AI 근거와 같은 줄(등교일·결석·위기행동 있는 날·없음 확인·기록 안 한 날)
    const [attendance, setAttendance] = useState("");
    useEffect(() => {
        let alive = true;
        setAttendance("");
        axios.get(`${API_BASE_URL}/api/v1/bip/students/${encodeURIComponent(head.code)}/attendance`, { params: { start_date: bip.PlanStart || undefined, end_date: planEnd } })
            .then(r => { if (alive) setAttendance(String(r.data?.line || "").replace(/ 건수·빈도 비교와[^]*$/, "")); }).catch(() => {});
        return () => { alive = false; };
    }, [head.code, bip.PlanStart, planEnd]);
    const summary = useMemo(() => [attendance && `- ${attendance.replace(/^\[([^\]]+)\]\s*/, "$1: ")}`, dataSummary(logs, behaviors, bip.PlanStart || ""), fid.text && `- ${fid.text}`].filter(Boolean).join("\n"), [attendance, logs, behaviors, bip.PlanStart, fid.text]);
    const outcome = outcomeOf(cur.choice);
    const extras = (cur.extra || "").split(",").filter(Boolean);
    const toggleExtra = (x: string) => set({ extra: (extras.includes(x) ? extras.filter(e => e !== x) : [...extras, x]).join(",") });
    const [extendTo, setExtendTo] = useState("");
    const ext = extendTo || addDays(bip.PlanEnd || today(), EXTEND_WEEKS * 7);
    const decisionDoc = () => ({ ...cur, date: cur.date || today(), author: cur.author ?? bip.Teacher ?? "" });
    const saveDecision = (b: Bip = bip, patch: Record<string, string> = {}) => save({ ...b, ProgressReport: JSON.stringify({ ...parseJson<any>(b.ProgressReport, {}), decision: { ...decisionDoc(), ...patch } }) });
    const extend = async () => {
        if (!confirm(`${info.label} 기간을 ${kDate(ext)}까지 늘리고 결정을 저장합니다. 진행할까요?`)) return;
        await saveDecision({ ...bip, PlanEnd: ext }, { extendedTo: ext, actions: cur.actions || `중재 기간 ${kDate(ext)}까지 연장` });
    };
    const runAI = async () => {
        setAi({ loading: true, text: "" });
        try {
            const r = await axios.post(`${API_BASE_URL}/api/v1/bip/students/${encodeURIComponent(head.code)}/ai-decision-recommendation`,
                { start_date: bip.PlanStart || undefined, end_date: planEnd }, { timeout: 240000 });
            setAi({ loading: false, text: r.data.analysis || "" });
        } catch (e) { setAi({ loading: false, text: "⚠️ " + err(e) }); }
    };
    const apply = (mode: ApplyMode) => set(mergeInto(cur, { rationale: ai.text.replace(/\*\*/g, "") }, mode));
    // 개별화교육지원팀 협의회 전 협의록 초안: 지금까지 자료 + 지난 협의 기록 + 고른 결정으로 미리 채운다
    const [minutes, setMinutes] = useState({ loading: false, text: "" });
    const [notesKey, setNotesKey] = useState(0);
    const runMinutes = async () => {
        setMinutes({ loading: true, text: "" });
        try {
            const r = await axios.post(`${API_BASE_URL}/api/v1/bip/students/${encodeURIComponent(head.code)}/ai-team-minutes-draft`,
                { start_date: bip.PlanStart || undefined, end_date: planEnd, summary, choice: [cur.choice, ...extras].filter(Boolean).join(", ") }, { timeout: 240000 });
            setMinutes({ loading: false, text: r.data.draft || "" });
        } catch (e) { setMinutes({ loading: false, text: "⚠️ " + err(e) }); }
    };
    const saveMinutes = async () => {
        try {
            await axios.post(`${API_BASE_URL}/api/v1/meeting-notes`, { meeting_type: "tier3", date: today(), content: minutes.text, author: cur.author ?? bip.Teacher ?? "", student_code: head.code });
            setMinutes({ loading: false, text: "" }); setNotesKey(k => k + 1);
            alert("이 학생 사례 협의 기록에 저장했습니다.");
        } catch (e) { alert("저장 실패: " + err(e)); }
    };
    const printMeta: [string, string][] = [["결정일", kDate(cur.date || today())], ["다음 점검일", kDate(cur.nextReview || "")], ["작성자", cur.author ?? bip.Teacher ?? ""]];
    const printSections: [string, string][] = [["대상 계획", `${info.label} ${bip.PlanName || ""} (${kDate(bip.PlanStart)} ~ ${kDate(bip.PlanEnd)})`], ["자료 요약", summary], ["결정", [cur.choice, extras.length ? `추가 조치: ${extras.join(", ")}` : ""].filter(Boolean).join("\n")], ["판단 근거", cur.rationale || ""], ["후속 조치", cur.actions || ""]];
    const meta: [string, React.ReactNode][] = [
        ["결정일", <Inp key="d" type="date" value={cur.date || today()} onChange={v => set({ date: v })} />],
        ["다음 점검일", <Inp key="n" type="date" value={cur.nextReview || ""} onChange={v => set({ nextReview: v })} />],
        ["작성자", <Inp key="a" value={cur.author ?? bip.Teacher ?? ""} onChange={v => set({ author: v })} />],
    ];
    const sections: [string, React.ReactNode][] = [
        ["대상 계획", <span key="p">{info.label} {bip.PlanName || ""} ({kDate(bip.PlanStart)} ~ {kDate(bip.PlanEnd)})</span>],
        ["자료 요약\n(자동)", <div key="s" style={{ whiteSpace: "pre-wrap" }}>{summary}</div>],
        ["결정", <div key="c">
            <Sel value={cur.choice || ""} onChange={v => set({ choice: v })} options={cur.choice && !CHOICES.includes(cur.choice) ? [...CHOICES, cur.choice] : CHOICES} />
            <div className="no-print" style={{ display: "flex", gap: 12, marginTop: 4, fontSize: "9pt" }}>추가 조치:
                {EXTRAS.map(([x]) => <label key={x} style={{ cursor: "pointer" }}><input type="checkbox" checked={extras.includes(x)} onChange={() => toggleExtra(x)} /> {x}</label>)}</div>
        </div>],
        ["판단 근거", <BankArea key="r" bank="decision:rationale" value={cur.rationale || ""} onChange={v => set({ rationale: v })} placeholder="자료의 어느 수치를 보고 결정했는지" rows={4} />],
        ["후속 조치", <BankArea key="x" bank="decision:actions" value={cur.actions || ""} onChange={v => set({ actions: v })} placeholder="누가·언제·무엇을" rows={3} />],
    ];
    return (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div style={card}>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    <button className="btn btn-ai" onClick={runAI} disabled={ai.loading}>🤖 의사결정 의견 초안 받기(판단 근거)</button>
                    <button className="btn btn-secondary" onClick={() => openPrint({ doc: "sections", heading: "데이터 기반 의사결정 기록", s: head, meta: printMeta, sections: printSections, limit: 1 })}>🖨️ 미리보기·인쇄</button>
                    <button className="btn btn-primary" onClick={() => saveDecision()}>💾 저장</button>
                </div>
                <div style={{ fontSize: "0.75rem", color: "#64748b", marginTop: 6 }}>{info.label} 기간({kDate(bip.PlanStart)} ~ {kDate(planEnd)}) 자료로 판단합니다. ⑤ 모니터링 차트와 함께 보세요. 2주 이상 개선이 없으면 수정, 4주 연속 목표 달성이면 종결·일반화를 검토합니다.</div>
                <AIBox text={ai.text} loading={ai.loading} onApply={apply} />
            </div>
            {(outcome || extras.length > 0) && !info.closed && (
                <div style={{ ...card, border: "1px solid #c7d2fe", background: "#eef2ff", display: "flex", flexDirection: "column", gap: 8 }}>
                    <b style={{ fontSize: "0.88rem" }}>➡️ 다음 단계</b>
                    {outcome === "유지" && (
                        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", fontSize: "0.84rem" }}>
                            {info.label} 기간을 <Inp type="date" value={ext} onChange={setExtendTo} width={150} />까지 늘립니다(기본 {EXTEND_WEEKS}주).
                            <button className="btn btn-primary" onClick={extend}>✅ 기간 연장하고 저장</button>
                        </div>
                    )}
                    {(outcome === "종결" || outcome === "수정" || outcome === "일반화") && (
                        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", fontSize: "0.84rem" }}>
                            {outcome === "종결" ? `${info.label}을 종결합니다.` : `${info.label}을 종결하고 행동중재계획${info.no + 1}${outcome === "일반화" ? "(일반화)" : ""}을 만듭니다.`} 먼저 결과 보고서를 쓰고, 보고서 화면 아래에서 마무리합니다.
                            <button className="btn btn-primary" onClick={async () => { await saveDecision(); goStep("report"); }}>💾 저장하고 ⑦ 결과 보고서로</button>
                        </div>
                    )}
                    {EXTRAS.filter(([x]) => extras.includes(x)).map(([x, k]) => (
                        <div key={k} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", fontSize: "0.84rem" }}>
                            {x}: 계획은 그대로 두고 문서를 씁니다.
                            <button className="btn btn-secondary" onClick={async () => { await saveDecision(); goStep(k); }}>💾 저장하고 {k === "support" ? "⑧ 추가지원신청서" : "⑨ 의료협력 모니터링 자료"}로</button>
                        </div>
                    ))}
                </div>
            )}
            {info.closed && <div style={{ ...card, fontSize: "0.84rem" }}>{info.label}은 종결되었습니다. 새 계획이 필요하면 ④ 행동중재계획에서 만드세요.</div>}
            <div style={sheetBox}><SectionSheet heading="데이터 기반 의사결정 기록" s={head} meta={meta} sections={sections} /></div>
            <div style={card}>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                    <b style={{ flex: 1, minWidth: 200 }}>🤝 개별화교육지원팀 협의록 초안 <span style={{ fontWeight: 500, fontSize: "0.78rem", color: "#64748b" }}>협의회 전에 지금까지 자료로 안건·현황·결정(안)을 미리 채웁니다</span></b>
                    <button className="btn btn-ai" onClick={runMinutes} disabled={minutes.loading}>{minutes.loading ? "초안 작성 중..." : "✨ 협의록 초안 만들기"}</button>
                </div>
                <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
                    <AutoArea value={minutes.text} onChange={v => setMinutes({ loading: false, text: v })} rows={minutes.text ? 12 : 3} placeholder="직접 쓰거나 초안을 받아 고쳐 쓰세요." />
                    <SentencePicker value={minutes.text} onChange={v => setMinutes({ loading: false, text: v })} groups={DOC_BANK["minutes:text"]} sep={"\n"} />
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                        <button className="btn btn-primary" onClick={saveMinutes} disabled={!minutes.text.trim()}>💾 사례 협의 기록에 저장</button>
                        <button className="btn btn-secondary" disabled={!minutes.text.trim()} onClick={() => openPrint({ doc: "sections", heading: "개별화교육지원팀 협의록", s: head, meta: [["협의일", kDate(today())]], sections: [["협의 내용", minutes.text]], limit: 1 })}>🖨️ 미리보기·인쇄</button>
                    </div>
                </div>
            </div>
            <MeetingNotesSection key={notesKey} apiUrl={API_BASE_URL} meetingType="tier3" title="이 학생 사례 협의 기록 (누적)" studentCode={head.code} />
        </div>
    );
}

// ⑧ 추가지원신청서 · ⑨ 의료협력 모니터링 자료 ─────────────
type DocKind = "medical" | "support";
const DOCS: Record<DocKind, { label: string; heading: string; meta: [string, string][]; sections: [string, string, string][] }> = {
    // 보호자가 진료 때 의사에게 전하는 1쪽: 약물 조정 등 치료 계획에 쓸 학교 관찰 수치(2026-11-28)
    medical: {
        label: "의료협력 모니터링 자료", heading: "의료협력을 위한 행동중재지원 모니터링 자료",
        meta: [["관찰 기간", "period"], ["약물 변경일", "change"], ["작성일", "date"], ["작성 교사", "author"]],
        sections: [
            ["복용 약물과 변경 내용", "meds", "약 이름·용량·먹는 시간, 바뀐 날짜와 내용(보호자 확인)"],
            ["학교 행동 관찰 수치", "numbers", "초안을 받으면 관찰 기간 수치로 먼저 채웁니다"],
            ["시간대·요일 패턴과 컨디션", "pattern", "많이 일어난 시간대·요일, 졸림·식사·수면·통증 관찰"],
            ["학교에서 하고 있는 행동지원", "support", "예방·교수·강화 핵심과 실행충실도"],
            ["의료진께 여쭙는 점", "ask", "예: 오후 시간대 행동 증가와 복용 시간의 관련성 검토 요청"],
        ],
    },
    support: {
        label: "추가지원신청서", heading: "추가 지원 신청서",
        meta: [["신청 대상", "to"], ["신청일", "date"], ["작성자", "author"], ["지원 기간", "period"]],
        sections: [
            ["신청 사유", "reason", "예: 학급 인력만으로는 위기 상황 안전 확보가 어려움"],
            ["행동 요약", "behavior", "초안을 받으면 행동 기록 수치로 먼저 채웁니다"],
            ["지금까지의 중재와 결과", "interventions", "시행한 중재와 효과, 한계"],
            ["필요한 지원 내용", "need", "예: 지원 인력 배치, 안정실 이용, 외부 전문가 자문, 교구·예산"],
            ["기대 효과와 평가 방법", "effect", "어떤 수치가 어떻게 달라지면 지원을 줄이거나 끝낼지"],
        ],
    },
};
// 예전 '의료협력의뢰서' 칸을 새 칸으로 옮겨 읽는다(저장해야 바뀐다)
const upgradeMedical = (c: Record<string, string>) => c.meds || c.numbers || c.ask || !(c.health || c.behavior || c.request || c.reason || c.interventions) ? c
    : { ...c, meds: c.health || "", numbers: c.behavior || "", support: c.interventions || "", ask: [c.reason, c.request].filter(Boolean).join("\n") };

// 의료협력 자료: 관찰 기간 수치와 차트(AI 없이 계산)
const WD = ["월", "화", "수", "목", "금"];
const r1 = (n: number) => Math.round(n * 10) / 10;
function medStats(logs: Log[], from: string, to: string) {
    const ls = logs.filter(l => { const d = dOf(l); return d && d >= from && d <= to; });
    const weeks = Math.max(1, (new Date(to).getTime() - new Date(from).getTime()) / 864e5 / 7 + 1 / 7);
    const ints = ls.map(l => parseInt(String(l["강도"] || "").charAt(0))).filter(n => n >= 1 && n <= 5);
    return { ls, n: ls.length, weeks: r1(weeks), perWeek: r1(ls.length / weeks), inten: ints.length ? r1(ints.reduce((a, b) => a + b, 0) / ints.length) : null,
        restraint: ls.filter(l => { const v = String(l["물리적제지여부"] || "").trim(); return v && v !== "X"; }).length };
}
function medNumbers(logs: Log[], from: string, to: string, change: string, fidText: string) {
    const a = medStats(logs, from, to);
    const lines = [`- 관찰 ${kDate(from)} ~ ${kDate(to)}(${a.weeks}주): 위기행동 ${a.n}건, 주당 평균 ${a.perWeek}건, 평균 강도 ${a.inten ?? "기록 없음"}${a.inten ? "/5" : ""}, 물리적 제지 ${a.restraint}건`];
    if (change) {
        const b = medStats(logs, addDays(change, -28), addDays(change, -1)), c = medStats(logs, change, addDays(change, 27) < to ? addDays(change, 27) : to);
        lines.push(`- 약물 변경일(${kDate(change)}) 전 4주: 주당 ${b.perWeek}건·강도 ${b.inten ?? "-"} → 변경 뒤 ${c.weeks}주: 주당 ${c.perWeek}건·강도 ${c.inten ?? "-"}`);
    }
    if (fidText) lines.push(`- ${fidText}`);
    return lines.join("\n");
}
function medCharts(logs: Log[], from: string, to: string, change: string): HandoverChartData {
    const { ls } = medStats(logs, from, to);
    const mon = (d: string) => addDays(d, -((new Date(d + "T00:00:00Z").getUTCDay() + 6) % 7));
    const monthly: { label: string; count: number }[] = [];
    for (let w = mon(from); w <= to; w = addDays(w, 7)) monthly.push({ label: `${+w.slice(5, 7)}/${+w.slice(8)}`, count: ls.filter(l => mon(dOf(l)) === w).length });
    const rank = (key: (l: Log) => string, n: number) => {
        const m = new Map<string, number>();
        ls.forEach(l => { const k = key(l); if (k && k !== "미상") m.set(k, (m.get(k) || 0) + 1); });
        return [...m.entries()].sort((x, y) => y[1] - x[1]).slice(0, n).map(([item, count]) => ({ item, count }));
    };
    const wd = WD.map((w, i) => ({ item: w, count: ls.filter(l => (new Date(dOf(l) + "T00:00:00Z").getUTCDay() + 6) % 7 === i).length }));
    return {
        monthly, times: rank(l => String(l["시간대"] || "").trim(), 4), functions: wd, types: rank(l => String(l["행동유형"] || "").trim(), 4), total: ls.length,
        titles: [`① 주마다 위기행동 몇 번 (전체 ${ls.length}번)`, "② 언제 많이 일어났나(시간대)", "③ 무슨 요일에 많았나", "④ 어떤 행동이 많았나"],
        note: `집계 ${kDate(from)} ~ ${kDate(to)}, 행동기록 1건을 1번으로 셈.${change ? ` 약물 변경일 ${kDate(change)}(①에서 그 주 앞뒤 비교).` : ""}`,
    };
}

export function ReferralStep({ kind, head, bip, setBip, save, logs, behaviors }: {
    kind: DocKind; head: StudentHead; bip: Bip; setBip: (b: Bip) => void; save: (b: Bip) => Promise<void>; logs: Log[]; behaviors: any[];
}) {
    const [ai, setAi] = useState({ loading: false, text: "" });
    const d = DOCS[kind];
    const store = useStore(bip, setBip, kind);
    const cur = kind === "medical" ? upgradeMedical(store.cur) : store.cur;
    const set = (patch: Record<string, string>) => store.set({ ...cur, ...patch });
    const titles = d.sections.map(x => x[0]);
    const from = cur.from || addDays(today(), -55), to = cur.to || today();
    const fid = planFidelity(bip, kind === "medical" ? from : bip.PlanStart, kind === "medical" ? to : undefined);
    const charts = useMemo(() => kind === "medical" ? medCharts(logs, from, to, cur.change || "") : undefined, [kind, logs, from, to, cur.change]);
    // 자료로 바로 쓸 수 있는 칸(AI 없이). 초안을 받을 때 비어 있는 칸만 먼저 채운다.
    const auto = (): Record<string, string> => kind === "medical"
        ? { meds: bip.MedicationStatus || "", numbers: medNumbers(logs, from, to, cur.change || "", fid.text) }
        : { behavior: [dataSummary(logs, behaviors, bip.PlanStart || ""), fid.text && `- ${fid.text}`].filter(Boolean).join("\n") };
    const runAI = async () => {
        const filled = mergeInto(cur, auto(), "empty");
        set(filled);
        setAi({ loading: true, text: "" });
        const decision = parseJson<any>(bip.ProgressReport, {}).decision || {};
        const ctx = [kind === "medical" ? `[시스템 집계 — 수치는 이 값만 쓴다]\n${medNumbers(logs, from, to, cur.change || "", fid.text)}` : dataSummary(logs, behaviors, bip.PlanStart || ""),
            kind === "medical" && charts ? `시간대 많은 순: ${charts.times.map(t => `${t.item} ${t.count}번`).join(", ") || "기록 없음"} / 요일: ${(charts.functions || []).map(t => `${t.item} ${t.count}번`).join(", ")}` : "",
            kind === "medical" ? `[교사 입력] 약물: ${filled.meds || "없음"} / 컨디션 관찰: ${cur.pattern || "없음"}` : "",
            ...["Antecedents", "Consequences", "Hypothesis", "Goals", "PreventionStrategies", "TeachingStrategies", "ReinforcementStrategies", "MedicationStatus", "AdditionalSupport", "EvaluationPlan"].map(k => bip[k] ? `${k}: ${bip[k]}` : ""),
            decision.choice ? `의사결정: ${decision.choice} — ${decision.rationale || ""}` : ""].filter(Boolean).join("\n");
        try {
            const r = await axios.post(`${API_BASE_URL}/api/v1/bip/students/${encodeURIComponent(head.code)}/ai-document-draft`,
                { kind, context: ctx, start_date: kind === "medical" ? from : bip.PlanStart || undefined, end_date: kind === "medical" ? to : today() }, { timeout: 240000 });
            setAi({ loading: false, text: r.data.analysis || "" });
        } catch (e) { setAi({ loading: false, text: "⚠️ " + err(e) }); }
    };
    const apply = (mode: ApplyMode) => {
        const parsed = splitNumbered(ai.text, titles);
        if (!Object.keys(parsed).length) { alert("AI 결과를 절별로 나누지 못했습니다."); return; }
        const patch: Record<string, string> = {};
        d.sections.forEach(([t, f]) => { if (parsed[t] && parsed[t].trim() !== "-") patch[f] = parsed[t]; });
        set(mergeInto(cur, patch, mode));
    };
    const dateVal = cur.date || today();
    const author = cur.author ?? bip.Teacher ?? "";
    const metaText = (f: string) => f === "date" ? kDate(dateVal) : f === "author" ? author : f === "change" ? kDate(cur.change) : f === "period" && kind === "medical" ? `${kDate(from)} ~ ${kDate(to)}` : cur[f] || "";
    const printMeta: [string, string][] = d.meta.map(([k, f]) => [k, metaText(f)]);
    const printSections: [string, string][] = d.sections.map(([k, f]) => [k, cur[f] || ""]);
    const meta: [string, React.ReactNode][] = d.meta.map(([k, f]) => [k,
        f === "period" && kind === "medical" ? <DateRange key={f} a={from} b={to} onA={v => set({ from: v })} onB={v => set({ to: v })} />
            : <Inp key={f} type={f === "date" || f === "change" ? "date" : "text"} value={f === "date" ? dateVal : f === "author" ? author : cur[f] || ""} onChange={v => set({ [f]: v })} />]);
    const sections: [string, React.ReactNode][] = d.sections.map(([t, f, ph]) => [t, <BankArea key={f} bank={`${kind}:${f}`} value={cur[f] || ""} onChange={v => set({ [f]: v })} placeholder={ph} rows={kind === "medical" ? 2 : 3} />]);
    const footer = kind === "medical" ? "※ 학교 교실 관찰 자료이며 진단·처방을 대신하지 않는다. 수치 변화는 약물과의 관련 가능성을 살피는 참고 자료이며 원인을 뜻하지 않는다." : undefined;
    return (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div style={card}>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    <button className="btn btn-ai" onClick={runAI} disabled={ai.loading}>🤖 {d.label} 초안 받기</button>
                    <button className="btn btn-secondary" onClick={() => openPrint({ doc: "sections", heading: d.heading, s: head, meta: printMeta, sections: printSections, charts, footer, limit: 1 })}>🖨️ 미리보기·인쇄</button>
                    <button className="btn btn-primary" onClick={() => save({ ...bip, ProgressReport: JSON.stringify({ ...parseJson<any>(bip.ProgressReport, {}), [kind]: { ...cur, date: dateVal, author, ...(kind === "medical" ? { from, to } : {}) } }) })}>💾 저장</button>
                </div>
                <div style={{ fontSize: "0.75rem", color: "#64748b", marginTop: 6 }}>
                    {kind === "medical" ? "보호자가 진료 때 의사에게 전하는 A4 1쪽 자료입니다. 관찰 기간과 약물 변경일을 정하면 수치·차트가 바뀝니다. 초안을 받으면 약물·수치 칸이 비어 있을 때 먼저 채웁니다." : "초안을 받으면 '행동 요약'이 비어 있을 때 행동 기록 수치로 먼저 채웁니다."}
                    {" "}외부로 보내기 전에 담당 부장·관리자 확인을 받으세요.
                </div>
                <AIBox text={ai.text} loading={ai.loading} onApply={apply} />
            </div>
            <div style={sheetBox}><SectionSheet heading={d.heading} s={head} meta={meta} sections={sections} extra={charts ? <HandoverCharts d={charts} /> : undefined} after={footer ? <div style={{ fontSize: "8.5pt", marginTop: 3 }}>{footer}</div> : undefined} dense={!!charts} /></div>
        </div>
    );
}

// ⑧ 다음 학년도 인수인계 자료 ─────────────────────────────
// 새 담임이 3월 전에 이 1쪽만 읽고 첫날부터 학생을 맞을 수 있게 한다. 행동중재계획(BIP)에 있는 내용
// (표적행동 정의·기능 가설·예방·교수·강화·위기대응)은 옮겨 적지 않고 BIP를 함께 넘긴다. 칸은 10개.
// ProgressReport JSON의 handover 키에 저장한다.
type Row = [string, string, string]; // 칸 이름, 저장 키, 안내 문구
export const HANDOVER_ROWS: Row[] = [
    ["한눈에 보는 학생", "summary", "강점, 좋아하는 것, 관계를 맺기 좋은 방법 (2줄)"],
    ["의사소통", "comm", "표현 수단(구어·AAC·몸짓), 알아듣는 지시 수준, 도움·거절·쉬기 표현 (2줄)"],
    ["건강·감각·안전", "health", "건강·복약 유의점, 감각 민감성, 신체 접촉·이동 안전 (2줄)"],
    ["올해 변화와 지금 상태", "recent", "최근 빈도·강도 변화, 안정 유지 기간, 대체행동 습득 정도 (2줄)"],
    ["행동 전에 보이는 신호", "signs", "행동이 커지기 전에 실제로 보인 모습 (2줄)"],
    ["꼭 해주세요", "must", "효과가 있었던 지원 최대 3가지"],
    ["피해주세요", "avoid", "행동을 키웠던 대응 최대 3가지"],
    ["올해 해 본 중재와 권고", "history", "효과 있었던 것·없었던 것, 3월 유지·변경 권고와 시작 Tier (2줄)"],
    ["3월 첫 2주", "start", "개학 전 준비물, 첫날 관계 맺기, 먼저 관찰할 것 (2줄)"],
    ["확인·협의할 것", "todo", "보호자 협의, 아직 모르는 정보, 행동중재지원팀 요청 (2줄)"],
];
// 한 줄에 두 칸을 나란히 두는 짝(1쪽 안에 들어가게)
const HANDOVER_PAIRS: [string, string][] = [["must", "avoid"]];
// AI 절 순서(백엔드 DOCUMENT_SPECS["handover"]와 같아야 한다)
const AI_TITLES = HANDOVER_ROWS.map(r => r[0]);

// 예전 양식(30칸·9칸)으로 저장된 내용을 지금 칸으로 옮긴다(빈 칸에만).
export function upgradeHandover(c: Record<string, string>): Record<string, string> {
    const n = { ...c };
    const fill = (to: string, ...from: string[]) => {
        if ((n[to] || "").trim()) return;
        const v = from.map(f => (n[f] || "").trim()).filter(Boolean).join("\n");
        if (v) n[to] = v;
    };
    fill("history", "works");
    fill("start", "march", "prep", "day1", "weeks");
    fill("signs", "stg1s");
    return n;
}

// 칸 목록 → SectionSheet 줄. 짝이 있는 칸은 한 줄에 나란히.
function handoverLines<T>(cell: (r: Row) => T): [string, T, string?, T?][] {
    const out: [string, T, string?, T?][] = [];
    const skip = new Set(HANDOVER_PAIRS.map(p => p[1]));
    HANDOVER_ROWS.forEach(r => {
        if (skip.has(r[1])) return;
        const pair = HANDOVER_PAIRS.find(p => p[0] === r[1]);
        const r2 = pair && HANDOVER_ROWS.find(x => x[1] === pair[1]);
        out.push(r2 ? [r[0], cell(r), r2[0], cell(r2)] : [r[0], cell(r)]);
    });
    return out;
}

export const schoolYearStart = () => { const t = today(); const y = +t.slice(0, 4), m = +t.slice(5, 7); return `${m >= 3 ? y : y - 1}-03-01`; };
const BIP_LABELS: [string, string][] = [
    ["TargetBehavior", "표적행동"], ["OperationalDefinition", "조작적 정의"], ["MedicationStatus", "약물"], ["Hypothesis", "기능평가 결과"],
    ["ReinforcerInfo", "강화제"], ["Goals", "중재목표"], ["PreventionStrategies", "예방"], ["TeachingStrategies", "교수"], ["ReinforcementStrategies", "강화"],
    ["Antecedents", "주요 선행사건"], ["Consequences", "주요 후속결과"],
    ["CrisisS1", "위기(전조) 신호"], ["CrisisR1", "위기(전조) 대응"], ["CrisisS2", "위기(고조) 신호"], ["CrisisR2", "위기(고조) 대응"],
    ["CrisisS3", "위기(대응·알림) 신호"], ["CrisisR3", "위기(대응·알림) 대응"], ["CrisisS4", "위기(분리·회복) 신호"], ["CrisisR4", "위기(분리·회복) 대응"],
    ["CrisisPlan", "위기(기타)"], ["CrisisNotify", "위기(알림·대처)"], ["CrisisReturn", "위기(복귀)"], ["CrisisHome", "위기(가정학습)"],
    ["HomeSupport", "가정 연계"], ["SupportTeam", "지원팀"], ["AdditionalSupport", "추가 지원 사항"], ["OtherConsiderations", "기타"],
];
const lvl = (l: Log) => +String(l["강도"] ?? "").trim().charAt(0) || 0;

// 시스템이 센 수치(AI가 직접 계산하지 않게 그대로 넘긴다). 집계 기준을 함께 적는다.
export function handoverStats(logs: Log[], start: string) {
    const t = today();
    const inYear = logs.filter(l => { const d = dOf(l); return d && d >= start && d <= t; });
    const ds = inYear.map(dOf).sort();
    const months: string[] = [];
    for (let i = 0; i < 12; i++) {
        const d = new Date(Date.UTC(+start.slice(0, 4), 2 + i, 1)), key = d.toISOString().slice(0, 7);
        if (key > t.slice(0, 7)) break;
        months.push(`${d.getUTCMonth() + 1}월 ${ds.filter(x => x.startsWith(key)).length}번`);
    }
    const r4 = addDays(t, -28), r8 = addDays(t, -56);
    const high = inYear.filter(l => lvl(l) >= 4).map(dOf).sort();
    const lastHigh = high[high.length - 1];
    const days = (a: string) => Math.round((Date.parse(t) - Date.parse(a)) / 86400000);
    return [
        `- 집계 기간: ${start} ~ ${t} (행동기록 1건 = 1번, 같은 날 여러 건은 따로 셈)`,
        `- 올해 행동 기록: 모두 ${ds.length}번 / 달마다: ${months.join(", ")}`,
        `- 최근 4주 ${ds.filter(d => d > r4).length}번, 그 전 4주 ${ds.filter(d => d > r8 && d <= r4).length}번 (등교일수 자료 없음: 건수만으로 효과를 단정하지 말 것)`,
        `- 강도별: ${[1, 2, 3, 4, 5].map(n => `강도${n} ${inYear.filter(l => lvl(l) === n).length}번`).join(", ")}, 강도 기록 없음 ${inYear.filter(l => !lvl(l)).length}번`,
        `- 마지막 기록일: ${ds[ds.length - 1] || "없음"}${ds.length ? ` (오늘까지 ${days(ds[ds.length - 1])}일)` : ""}`,
        `- 마지막 강도 4 이상 행동: ${lastHigh ? `${lastHigh} (그 뒤 ${days(lastHigh)}일 동안 강도 4 이상 없음)` : "올해 없음"}`,
    ].join("\n");
}

// 올해 월별 Tier(월별 표 기준). 그 달 표가 하나도 없으면 level ''.
export async function fetchTierMonths(code: string): Promise<TierMonth[]> {
    try {
        const r = await axios.get(`${API_BASE_URL}/api/v1/tier-monthly/student/${encodeURIComponent(code)}`);
        return (r.data?.months || []).map((m: any) => {
            const any = m.ready?.cico || m.ready?.sst || m.ready?.t3;
            const two = [m.cico ? "CICO" : "", m.sst?.length ? "SST" : ""].filter(Boolean).join("·");
            const level = m.t3 === "Tier3+" ? "Tier3+" : m.t3 ? "Tier3" : two ? "Tier2" : any ? "Tier1" : "";
            return { month: m.month, level, detail: level === "Tier2" ? two : level.startsWith("Tier3") && two ? `+${two}` : "" };
        });
    } catch { return []; }
}
const tierText = (t: TierMonth[]) => t.length ? t.map(x => `${x.month}월 ${x.level || "표 없음"}${x.detail ? `(${x.detail})` : ""}`).join(", ") : "자료 없음";

// ⑧ 탭과 Tier 현황 '인수인계 자료 일괄 생성'이 함께 쓴다.
export async function requestHandoverDraft(code: string, bip: Bip, logs: Log[], behaviors: any[]): Promise<string> {
    return (await requestHandover(code, bip, logs, behaviors, false)).analysis || "";
}

async function requestHandover(code: string, bip: Bip, logs: Log[], behaviors: any[], includeExamples: boolean) {
    const pr = parseJson<any>(bip.ProgressReport, {});
    const fba = parseJson<any>(bip.FBAReport, {}).sections || {};
    const obj = (label: string, o: any) => o && Object.values(o).some(Boolean) ? [label, ...Object.entries(o).map(([k, v]) => v ? `${k}: ${v}` : "")] : [];
    const [tiers, sums] = await Promise.all([fetchTierMonths(code), fetchBehaviorSummaries(code, behaviors, pr.start || bip.PlanStart || "", today()).catch(() => [])]);
    const r1 = (v: number | null | undefined) => (v == null ? "기록 없음" : String(Math.round(v * 10) / 10));
    const measured = sums.map(r => `- [${r.type}] ${r.label} (${r.unit}): 중재 전 ${r.preN ? `${r.preN}회 평균 ${r1(r.preMean)}` : (r.baseline || "기록 없음")} → 중재 중 ${r.postN}회 평균 ${r1(r.postMean)}, 최근 4회 평균 ${r1(r.recentMean)}, 실행충실도 ${r.fidelity == null ? "기록 없음" : `${r.fidelityN}회 중 ${r.fidelity}%`}`);
    const ctx = [
        "[시스템 집계 — 수치는 이 값만 쓴다]", handoverStats(logs, schoolYearStart()),
        `- 올해 월별 지원 단계(월별 Tier 표): ${tierText(tiers)}`,
        ...(measured.length ? ["[표적행동별 측정 결과 — 효과·습득 판단 근거]", ...measured] : []),
        "[자료 요약]", dataSummary(logs, behaviors, bip.PlanStart || ""),
        "[행동중재계획]", ...BIP_LABELS.map(([k, l]) => bip[k] ? `${l}: ${bip[k]}` : ""),
        "[FBA 결과 보고서]", ...Object.entries(fba).map(([k, v]) => v ? `${k}: ${v}` : ""),
        "[중재 결과 보고서]", ...Object.entries(pr.sections || {}).map(([k, v]) => v ? `${k}: ${v}` : ""),
        pr.decision?.choice ? `[최근 의사결정] ${pr.decision.choice} — ${pr.decision.rationale || ""}` : "",
        ...obj("[의료협력 의뢰서]", pr.medical), ...obj("[추가 지원 신청서]", pr.support),
    ].filter(Boolean).join("\n");
    const r = await axios.post(`${API_BASE_URL}/api/v1/bip/students/${encodeURIComponent(code)}/ai-document-draft`,
        { kind: "handover", context: ctx, start_date: schoolYearStart(), end_date: today(), include_handover_examples: includeExamples },
        { timeout: 240000 });
    return r.data as { analysis?: string; examples?: string };
}
// AI 결과를 handover 칸으로 나눈다. 못 나누면 null.
// 근거 없는 채움('데이터 없음(확인 필요)' 등)은 문장·괄호 단위로 빼고, 남는 게 없으면 칸을 비워 둔다. 부정확한 내용보다 빈 칸이 낫다.
// 실행 계획 칸(3월 첫 2주 start, 확인·협의할 것 todo)은 '확인'이 할 일이므로 그대로 둔다.
const FILLER = /확인\s*필요|데이터\s*없|자료\s*없|자료에\s*없|정보\s*없|정보는\s*없|기록은\s*없|미상|미입력|알\s*수\s*없/;
const FILLER_PAREN = /\s*\([^)]*(확인\s*필요|없음|미상|미입력)[^)]*\)/g;
export function dropFiller(v: string) {
    return v.split("\n").map(l => {
        const m = l.match(/^[\s\-•·*]*/)![0];
        const body = l.slice(m.length).replace(FILLER_PAREN, "");
        const kept = body.split(/(?<=\.)\s+/).filter(x => x.trim() && !FILLER.test(x)).join(" ").trim();
        return kept && /[가-힣A-Za-z0-9]/.test(kept) ? "- " + kept : "";
    }).filter(Boolean).join("\n");
}
export function parseHandover(text: string): Record<string, string> | null {
    const parsed = splitNumbered(text, AI_TITLES);
    const patch: Record<string, string> = {};
    // 양식 분량(칸마다 2줄, 꼭 해주세요·피해주세요 최대 3가지)을 넘는 줄은 뺀다 → A4 1쪽 안에서 거의 그대로 제출
    const cap = (f: string, v: string) => v.split("\n").filter(l => l.trim()).slice(0, f === "must" || f === "avoid" ? 3 : 2).join("\n");
    HANDOVER_ROWS.forEach(([t, f]) => { const v = parsed[t] && cap(f, f === "todo" || f === "start" ? parsed[t] : dropFiller(parsed[t])); if (v) patch[f] = v; });
    return Object.keys(patch).length ? patch : null;
}

const PAGE_LIMIT = 1000; // 차트 4개와 함께 A4 1쪽(여백 12mm)에 들어가는 본문 권장치

export function HandoverStep({ head, bip, setBip, save, logs, behaviors }: {
    head: StudentHead; bip: Bip; setBip: (b: Bip) => void; save: (b: Bip) => Promise<void>; logs: Log[]; behaviors: any[];
}) {
    const store = useStore(bip, setBip, "handover");
    const cur = useMemo(() => upgradeHandover(store.cur), [store.cur]);
    const set = (patch: Record<string, string>) => store.set({ ...cur, ...patch });
    const [ai, setAi] = useState({ loading: false, text: "" });
    const [examples, setExamples] = useState<Record<string, string[]> | null>(null);
    const start = schoolYearStart();
    const [tiers, setTiers] = useState<TierMonth[]>([]);
    useEffect(() => { let alive = true; setTiers([]); fetchTierMonths(head.code).then(t => { if (alive) setTiers(t); }); return () => { alive = false; }; }, [head.code]);
    const [dist, setDist] = useState<Pick<HandoverChartData, "times" | "functions" | "types"> & { unknown?: number }>({ times: [] });
    useEffect(() => {
        let alive = true;
        setDist({ times: [] });
        axios.get(`${API_BASE_URL}/api/v1/bip/students/${encodeURIComponent(head.code)}/fba-evidence`, { params: { start_date: start, end_date: today() } })
            .then(r => {
                if (!alive) return;
                const m = r.data?.deterministic_metrics || {};
                const top = (k: string, n: number) => (m[k] || []).filter((x: any) => x.item && x.item !== "미상").slice(0, n);
                setDist({ times: top("time_slot_distribution", 4), functions: top("teacher_inferred_function_distribution", 4), types: top("behavior_type_distribution", 4), unknown: m.function_unknown_count });
            }).catch(() => {});
        return () => { alive = false; };
    }, [head.code, start]);
    const charts: HandoverChartData = useMemo(() => {
        const inYear = logs.filter(l => { const d = dOf(l); return d && d >= start && d <= today(); });
        const ds = inYear.map(dOf);
        const monthly: { label: string; count: number }[] = [];
        for (let i = 0; i < 12; i++) {
            const d = new Date(Date.UTC(+start.slice(0, 4), 2 + i, 1)), key = d.toISOString().slice(0, 7);
            if (key > today().slice(0, 7)) break;
            monthly.push({ label: `${d.getUTCMonth() + 1}월`, count: ds.filter(x => x.startsWith(key)).length });
        }
        const { unknown, ...rest } = dist;
        const note = `집계 ${kDate(start)} ~ ${kDate(today())}, 행동기록 1건을 1번으로 셈. ②~④는 많은 순 일부만 표시(미상 제외).`
            + (unknown != null ? ` ③ 기능 미기록 ${unknown}번.` : "");
        return { monthly, ...rest, tiers, total: ds.length, note: note + " ⑤는 월별 Tier 표 기준." };
    }, [logs, start, dist, tiers]);
    const len = (keys: string[]) => keys.reduce((n, f) => n + (cur[f] || "").length, 0);
    const total = len(HANDOVER_ROWS.map(r => r[1]));
    const y = +start.slice(0, 4);
    // 건강·감각·안전은 ⓪ 학생정보(꼭 알아 둘 점 + 건강면 앞 2문장)에서 옮긴다. 학생정보는 AI에 보내지 않으므로
    // '초안 받기'를 누를 때 화면 안에서 빈 칸에만 먼저 넣는다(AI가 실패해도 남는다).
    const runAI = async () => {
        const pf = parseJson<any>(bip.ProgressReport, {}).profile || {};
        const sentences = String(pf.health || "").replace(/\s+/g, " ").split(/(?<=[.다함음])\s+/).filter(x => x.trim() && !x.includes("특이사항 없음")).slice(0, 2).join(" ");
        const health = [pf.flags && `꼭 알아 둘 점: ${pf.flags}`, sentences].filter(Boolean).join("\n");
        if (health) set(mergeInto(cur, { health }, "empty"));
        setAi({ loading: true, text: "" });
        setExamples(null);
        try {
            const result = await requestHandover(head.code, bip, logs, behaviors, true);
            setAi({ loading: false, text: result.analysis || "" });
            const sections = splitNumbered(result.examples || "", AI_TITLES);
            setExamples(Object.fromEntries(HANDOVER_ROWS.map(([title, field]) => {
                const lines = (sections[title] || "").split("\n")
                    .filter(line => /^\s*[-•]\s+/.test(line))
                    .map(line => line.replace(/^\s*[-•]\s+/, "").trim())
                    .filter(line => line && !FILLER.test(line) && /[가-힣A-Za-z0-9]/.test(line));
                const unique = new Map(lines.map(line => [line.replace(/[\s.,!?·]/g, ""), line]));
                return [field, [...unique.values()].slice(0, 12)];
            })));
        }
        catch (e) { setAi({ loading: false, text: "⚠️ " + err(e) }); }
    };
    const apply = (mode: ApplyMode) => {
        const patch = parseHandover(ai.text);
        if (!patch) { alert("AI 결과를 칸별로 나누지 못했습니다."); return; }
        set(mergeInto(cur, patch, mode));
    };
    const dateVal = cur.date || today();
    const yearVal = cur.year || `${y}학년도 → ${y + 1}학년도`;
    const author = cur.author ?? bip.Teacher ?? "";
    const metaDef: [string, string, string][] = [["인계 학년도", "year", yearVal], ["작성일", "date", dateVal], ["인계 교사", "author", author], ["인수 교사", "receiver", cur.receiver || ""]];
    // 입력 없이 자동으로 들어가는 줄: 표적행동(BIP). 지원 단계는 차트 아래 달마다 띠로 보인다.
    const auto: [string, string][] = [["표적행동(BIP)", bip.TargetBehavior || "행동중재계획에 없음"]];
    const printMeta: [string, string][] = [...metaDef.map(([k, f, v]): [string, string] => [k, f === "date" ? kDate(v) : v]), ...auto];
    const meta: [string, React.ReactNode][] = [...metaDef.map(([k, f, v]): [string, React.ReactNode] => [k, <Inp key={f} type={f === "date" ? "date" : "text"} value={v} onChange={x => set({ [f]: x })} />]), ...auto];
    const area = ([, f, ph]: Row) => <BankArea key={f} bank={`handover:${f}`} value={cur[f] || ""} onChange={v => set({ [f]: v })} placeholder={ph} rows={2} />;
    const sections = handoverLines<React.ReactNode>(area);
    const printSections = handoverLines<string>(([, f]) => cur[f] || "");
    const footer = "※ 표적행동 정의·기능 가설·예방·교수·강화 전략과 위기대응 절차는 행동중재계획(BIP)을 함께 인계한다.";
    const warn = (n: number, max: number, label: string) => <span style={{ color: n > max ? "#dc2626" : "#475569" }}>{label} {n.toLocaleString()}자 / 권장 {max.toLocaleString()}자 이하</span>;
    return (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div style={card}>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    <button className="btn btn-ai" onClick={runAI} disabled={ai.loading}>🤖 인수인계 자료 초안 받기(올해 자료 전체)</button>
                    <button className="btn btn-secondary" onClick={() => openPrint({ doc: "sections", heading: "다음 학년도 행동지원 인수인계 자료", s: head, meta: printMeta, sections: printSections, charts, footer, limit: 1 })}>🖨️ 미리보기·인쇄</button>
                    <button className="btn btn-primary" onClick={() => save({ ...bip, ProgressReport: JSON.stringify({ ...parseJson<any>(bip.ProgressReport, {}), handover: { ...cur, year: yearVal, date: dateVal, author } }) })}>💾 저장</button>
                </div>
                {tiers.length > 0 && !tiers.some(t => t.level.startsWith("Tier3") || /CICO/.test(t.detail)) && (
                    <div style={{ marginTop: 8, padding: "8px 12px", borderRadius: 8, background: "#f0fdf4", border: "1px solid #bbf7d0", fontSize: "0.8rem", color: "#166534", fontWeight: 700 }}>
                        ✅ 인수인계 자료 제출 대상(올해 CICO·Tier3)이 아닌 학생입니다. 제출하지 않아도 됩니다(필요할 때만 쓰세요).
                    </div>
                )}
                <div style={{ fontSize: "0.75rem", color: "#64748b", marginTop: 6 }}>
                    A4 1쪽, 칸 10개입니다. 표적행동·기능·예방·교수·강화·위기대응은 행동중재계획(BIP)을 함께 넘기므로 여기 다시 적지 않습니다. 초안과 예시 문장을 검토하고 필요한 내용을 고른 뒤 저장하세요.
                </div>
                {cur.ai && (
                    <div style={{ marginTop: 8, padding: "8px 12px", borderRadius: 8, background: "#fffbeb", border: "1px solid #fde68a", fontSize: "0.8rem", display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                        <b style={{ color: "#b45309" }}>⚠️ {cur.ai}</b> 내용을 확인·수정한 뒤 표시를 지우고 저장하세요.
                        <button className="btn btn-secondary" onClick={() => set({ ai: "" })}>검토 완료</button>
                    </div>
                )}
                <AIBox text={ai.text} loading={ai.loading} onApply={apply} canReplace />
                {examples && (
                    <section className="no-print" style={{ marginTop: 12 }}>
                        <strong>학생 기록에 근거한 예시 문장</strong>
                        <p style={{ margin: "4px 0", fontSize: "0.8rem" }}>
                            체크하면 해당 칸 끝에 추가됩니다. 반영한 문장은 아래 작성 칸에서 수정하세요.
                            기록이 부족한 항목은 후보가 10개 미만일 수 있습니다.
                        </p>
                        {HANDOVER_ROWS.map(([title, field]) => (
                            <div key={field}>
                                {examples[field].length ? (
                                    <SentencePicker value={cur[field] || ""} onChange={value => set({ [field]: value })}
                                        groups={[{ group: title, items: examples[field] }]}
                                        isOn={sentence => (cur[field] || "").split("\n").some(line => line.trim() === "- " + sentence)}
                                        onToggle={sentence => {
                                            const entry = "- " + sentence;
                                            const value = cur[field] || "";
                                            const lines = value.split("\n");
                                            const next = lines.some(line => line.trim() === entry)
                                                ? lines.filter(line => line.trim() !== entry).join("\n")
                                                : [value.trimEnd(), entry].filter(Boolean).join("\n");
                                            set({ [field]: next });
                                        }}
                                        label={`${title} (${examples[field].length}개)`} />
                                ) : (
                                    <p style={{ margin: "4px 0", fontSize: "0.8rem" }}>{title} · 제시할 후보 없음</p>
                                )}
                            </div>
                        ))}
                    </section>
                )}
            </div>
            <div style={{ fontSize: "0.8rem", fontWeight: 700, display: "flex", gap: 16, flexWrap: "wrap" }}>
                {warn(total, PAGE_LIMIT, "본문")}
                {total > PAGE_LIMIT && <span style={{ color: "#dc2626" }}>— 인쇄하면 1쪽을 넘을 수 있습니다. 칸마다 2줄 안으로 줄여 주세요.</span>}
            </div>
            <div style={sheetBox}><SectionSheet heading="다음 학년도 행동지원 인수인계 자료" s={head} meta={meta} sections={sections} extra={<HandoverCharts d={charts} />} after={<div style={{ fontSize: "8.5pt", marginTop: 3 }}>{footer}</div>} dense /></div>
        </div>
    );
}

// ⓪ 학생정보 및 이해자료 ─────────────────────────────────
// 학교 '학생정보 및 이해자료'(학습면·생활면·건강면)를 교육 기초자료로 다시 묶은 1쪽 양식.
// 칸: 경은PBS 지원 단계(자동) + 학습면·생활면·건강면·기타 유의사항(입력 4칸, 꼭 알아 둘 점 체크는 기타 칸 위).
// 주민등록번호·주소·연락처·보호자 이름은 받지 않는다(학교 업무관리시스템 자료를 따른다).
export const PROFILE_ROWS: Row[] = [
    ["학습면", "learning", "의사소통(표현·이해), 읽기·쓰기, 수·인지·생활기능, 수업 참여·착석·촉구, 학습 강점·선호 활동"],
    ["생활면", "life", "식사·급식, 용변·신변·옷 입기, 이동·등하교·인계, 또래·교사 관계, 일과·생활 습관"],
    ["건강면", "health", "건강·컨디션, 복약·뇌전증·질환, 의료적 지원·보장구, 알레르기·감각 민감성, 응급 대처"],
    ["기타 유의사항", "guide", "선호·강화제, 효과적인 지도·전환 방법, 위기행동 유의점(상세는 BIP 참고), 지원 인력·가정 협력"],
];
const PROFILE_GROUPS: Record<string, BankGroup[]> = {
    ...PROFILE_BANK,
    learning: [...PROFILE_BANK.learning, ...PROFILE_BANK.comm.map(g => ({ ...g, group: `의사소통: ${g.group}` }))],
};
const PROFILE_LIMIT = 1500; // 머리 표·지원 단계 줄과 함께 A4 1쪽에 들어가는 본문 권장치

// 경은PBS 지원 단계: TierStatus(이번 달)와 행동중재계획에서 자동으로 만든다.
const TIER_DESC: [string, string][] = [
    ["Tier3+", "외부 기관 연계 집중 지원"], ["Tier3", "개별 행동중재계획(BIP)"],
    ["Tier2(CICO)", "매일 행동 점검(CICO)"], ["Tier2(SST)", "사회성 기술 소집단(SST)"],
];
export function pbsSupportText(tier: string, bip: Bip) {
    const on = TIER_DESC.filter(([k]) => tier.split(" · ").includes(k));
    const stage = on.length ? `${tier} — ${on.map(([, d]) => d).join(", ")}` : "Tier1 — 보편적 행동지원(학급 기대행동·토큰)";
    const tb = (bip.TargetBehavior || "").trim();
    return tb ? `${stage}\n표적행동: ${tb} (자세한 내용은 행동중재계획 참고)` : stage;
}

// 문장 추가·제거 헬퍼(학생정보 문단형)
const cleanJoin = (base: string, add: string) => [base.trimEnd(), add].filter(Boolean).join(" ");
const cleanRemove = (base: string, target: string) =>
    base.replace(target, "").replace(/[ \t]{2,}/g, " ").replace(/ *\n */g, "\n").replace(/\n{2,}/g, "\n").trim();

// 학생정보 예시 문장 고르기: 경은학교 학생 이해 체크리스트(전 영역 교차 상반·추천 지원)
function ProfileSentencePicker({ value, onChange, groups, domains, allPickedIds, recommendations, suggestedOptions, suggestedIds, suggestedDomains }: {
    value: string; onChange: (v: string) => void; groups: BankGroup[]; domains: ChecklistDomain[]; allPickedIds: Set<string>; recommendations?: BankGroup[]; suggestedOptions: Map<string, string[]>; suggestedIds: Map<string, { text: string; tentative?: boolean }>; suggestedDomains: Set<string>;
}) {
    const [styleIdx, setStyleIdx] = useState<Record<string, number>>({});
    const details = React.useRef<HTMLDetailsElement>(null);
    useEffect(() => {
        if (recommendations?.length && details.current) details.current.open = true;
    }, [recommendations]);
    const text = value || "";
    const combinedIds = new Set([...allPickedIds, ...[...suggestedIds].filter(([, match]) => !match.tentative).map(([id]) => id)]);

    const matchedVariant = (domKey: string, opt: string): string | null => {
        const variants = CHECKLIST_SENTENCE_BANK[domKey]?.[opt] || [];
        const original = suggestedIds.get(itemKey(domKey, opt))?.text;
        return variants.find(v => text.includes(v)) || (original && text.includes(original) ? original : null);
    };

    const toggleOption = (domKey: string, opt: string, domIdx: number) => {
        const existing = matchedVariant(domKey, opt);
        if (existing) {
            onChange(cleanRemove(text, existing));
            return;
        }
        const variants = CHECKLIST_SENTENCE_BANK[domKey]?.[opt] || [];
        const sIdx = styleIdx[domKey] ?? (domIdx % 3);
        const sentence = suggestedIds.get(itemKey(domKey, opt))?.text || variants[sIdx % variants.length];
        if (!sentence) return;
        onChange(cleanJoin(text, sentence));
    };

    const cycleStyle = (dom: ChecklistDomain, domIdx: number) => {
        const nextIdx = ((styleIdx[dom.key] ?? (domIdx % 3)) + 1) % 3;
        setStyleIdx(prev => ({ ...prev, [dom.key]: nextIdx }));
        let nextText = text;
        dom.options.forEach((opt, i) => {
            const cur = (CHECKLIST_SENTENCE_BANK[dom.key]?.[opt] || []).find(v => nextText.includes(v));
            if (cur) {
                const variants = CHECKLIST_SENTENCE_BANK[dom.key]?.[opt] || [];
                const replacement = variants[(nextIdx + i) % variants.length];
                if (replacement) nextText = nextText.replace(cur, replacement);
            }
        });
        if (nextText !== text) onChange(nextText);
    };

    const fillUnchecked = () => {
        let nextText = text;
        domains.forEach((dom, idx) => {
            const hasAny = dom.options.some(opt => (CHECKLIST_SENTENCE_BANK[dom.key]?.[opt] || []).some(v => nextText.includes(v)));
            if (!hasAny) {
                const variants = CHECKLIST_SENTENCE_BANK[dom.key]?.["미확인"] || [];
                const sentence = variants[(styleIdx[dom.key] ?? (idx % 3)) % variants.length];
                if (sentence) nextText = cleanJoin(nextText, sentence);
            }
        });
        if (nextText !== text) onChange(nextText);
    };

    const hasBank = (t: string) => text.includes(t);
    const toggleBank = (t: string) => onChange(hasBank(t) ? cleanRemove(text, t) : cleanJoin(text, t));

    const activeDomains = domains.filter(d => d.options.some(opt => matchedVariant(d.key, opt))).length;
    const checklistCount = domains.reduce((k, d) => k + d.options.filter(opt => matchedVariant(d.key, opt)).length, 0);
    const bankCount = groups.reduce((k, g) => k + g.items.filter(hasBank).length, 0);
    const totalCount = checklistCount + bankCount;

    return (
        <details ref={details} className="no-print" style={{ marginTop: 4, fontSize: "8.5pt" }}>
            <summary style={{ cursor: "pointer", color: "#4338ca", fontWeight: 700 }}>
                ＋ 예시 문장 고르기{totalCount ? ` (${totalCount}개 넣음)` : ""}
            </summary>
            <div style={{ padding: "8px 4px 4px", display: "flex", flexDirection: "column", gap: 10 }}>
                {domains.length > 0 && (
                    <div style={{ background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: 8, padding: 10 }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 6, marginBottom: 8 }}>
                            <div style={{ fontWeight: 800, color: "#1e293b", fontSize: "8.5pt" }}>
                                경은학교 학생 이해 체크리스트 ({activeDomains}/{domains.length}개 영역 선택됨)
                            </div>
                            <button
                                type="button"
                                onClick={fillUnchecked}
                                style={{ padding: "2px 8px", borderRadius: 6, border: "1px solid #cbd5e1", background: "#fff", color: "#475569", fontSize: "7.5pt", fontWeight: 700, cursor: "pointer" }}
                            >
                                미선택 영역 &apos;미확인&apos; 일괄 채우기
                            </button>
                        </div>
                        {!!recommendations?.length && (
                            <div style={{ marginBottom: 8, padding: 8, background: "#eff6ff", borderRadius: 6 }}>
                                <strong>전년도 자료에서 추천한 문장</strong>
                                {recommendations.map(group => (
                                    <div key={group.group} style={{ marginTop: 4 }}>
                                        <div style={{ color: "#475569", fontWeight: 700 }}>{group.group}</div>
                                        {group.items.map(sentence => (
                                            <label key={sentence} style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
                                                <input type="checkbox" checked={hasBank(sentence)} onChange={() => toggleBank(sentence)} />
                                                <span>{sentence}</span>
                                            </label>
                                        ))}
                                    </div>
                                ))}
                            </div>
                        )}
                        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(250px, 1fr))", gap: 8 }}>
                            {domains.map((dom, domIdx) => {
                                const picked = dom.options.filter(opt => matchedVariant(dom.key, opt));
                                const related = suggestedDomains.has(dom.key);
                                return (
                                    <div key={dom.key} style={{ padding: 8, borderRadius: 6, border: related || picked.length ? "1px solid #93c5fd" : "1px solid #e2e8f0", background: related ? "#eff6ff" : "#fff" }}>
                                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 5 }}>
                                            <span style={{ fontWeight: 700, color: "#334155", fontSize: "8pt" }}>
                                                {dom.label}{related && <span style={{ marginLeft: 4, color: "#1d4ed8" }}>추천 영역</span>}{picked.length > 0 && <span style={{ marginLeft: 4, color: "#059669" }}>✓</span>}
                                            </span>
                                            {picked.length > 0 && (
                                                <button
                                                    type="button"
                                                    onClick={() => cycleStyle(dom, domIdx)}
                                                    title="같은 선택 항목을 다른 문장 스타일로 바꿔 봅니다"
                                                    style={{ padding: "1px 6px", borderRadius: 5, border: "1px solid #cbd5e1", background: "#f8fafc", color: "#475569", fontSize: "7.2pt", fontWeight: 700, cursor: "pointer" }}
                                                >
                                                    다른 표현 ↻
                                                </button>
                                            )}
                                        </div>
                                        <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
                                            {dom.options.map(opt => {
                                                const active = picked.includes(opt);
                                                const id = itemKey(dom.key, opt);
                                                const suggested = suggestedIds.get(id);
                                                const relatedIds = suggested ? new Set([...combinedIds].filter(other => other !== id)) : combinedIds;
                                                const nearby = [...picked, ...(suggestedOptions.get(dom.key) || [])].filter(item => item !== opt);
                                                const rel = active ? "normal" : getOptionRelation(dom.key, opt, nearby, relatedIds);
                                                const conflicting = rel === "conflicting";
                                                const recommended = !conflicting && (Boolean(suggested) || rel === "recommended");
                                                return (
                                                    <button
                                                        key={opt}
                                                        type="button"
                                                        disabled={conflicting}
                                                        title={
                                                            conflicting
                                                                ? "현재 선택 또는 전년도 추천과 동시에 해당하기 어려운 항목입니다."
                                                                : recommended
                                                                    ? suggested?.tentative ? "전년도 기록과 관련된 검토 후보입니다." : suggested ? "전년도 기록에 근거한 추천 항목입니다." : "함께 고려할 추천 항목입니다."
                                                                    : undefined
                                                        }
                                                        onClick={() => toggleOption(dom.key, opt, domIdx)}
                                                        style={{
                                                            padding: "2px 7px",
                                                            borderRadius: 999,
                                                            fontSize: "7.5pt",
                                                            fontWeight: active || recommended ? 700 : 500,
                                                            border: active
                                                                ? "1px solid #1e3a8a"
                                                                : conflicting
                                                                    ? "1px solid #ef4444"
                                                                    : recommended
                                                                        ? "1px solid #2563eb"
                                                                        : "1px solid #cbd5e1",
                                                            background: active
                                                                ? "#1e3a8a"
                                                                : conflicting
                                                                    ? "#fee2e2"
                                                                    : recommended
                                                                        ? "#dbeafe"
                                                                        : "#fff",
                                                            color: active
                                                                ? "#fff"
                                                                : conflicting
                                                                    ? "#b91c1c"
                                                                    : recommended
                                                                        ? "#1d4ed8"
                                                                        : "#334155",
                                                            textDecoration: conflicting ? "line-through" : "none",
                                                            opacity: conflicting ? 0.85 : 1,
                                                            cursor: conflicting ? "not-allowed" : "pointer",
                                                        }}
                                                    >
                                                        {opt}
                                                    </button>
                                                );
                                            })}
                                        </div>
                                    </div>
                                );
                            })}
                        </div>
                        <div style={{ fontSize: "7.5pt", color: "#64748b", marginTop: 6, display: "flex", flexWrap: "wrap", gap: "4px 10px", alignItems: "center" }}>
                            <span>버튼을 누르면 특성 문장이 위 입력칸에 바로 들어가며 직접 수정할 수 있습니다.</span>
                            <span style={{ color: "#1d4ed8", fontWeight: 700 }}>■ 푸른색: 연관 추천</span>
                            <span style={{ color: "#b91c1c", fontWeight: 700 }}>■ 붉은색: 동시 해당 불가</span>
                        </div>
                    </div>
                )}
                {groups.length > 0 && (
                    <div>
                        {domains.length > 0 && <div style={{ fontWeight: 700, color: "#64748b", fontSize: "8pt", marginBottom: 4 }}>세부 예시 문장 (체크해 추가)</div>}
                        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "4px 14px" }}>
                            {groups.map(g => (
                                <div key={g.group}>
                                    <div style={{ fontWeight: 700, color: "#475569", margin: "4px 0 2px" }}>{g.group}</div>
                                    {g.items.map(t => (
                                        <label key={t} style={{ display: "flex", gap: 4, alignItems: "flex-start", cursor: "pointer", lineHeight: 1.45, padding: "1px 0" }}>
                                            <input type="checkbox" checked={hasBank(t)} onChange={() => toggleBank(t)} style={{ marginTop: 2 }} />
                                            <span style={{ color: hasBank(t) ? "#1e293b" : "#475569" }}>{t}</span>
                                        </label>
                                    ))}
                                </div>
                            ))}
                        </div>
                    </div>
                )}
            </div>
        </details>
    );
}

export function ProfileStep({ head, bip, setBip, save, tier }: {
    head: StudentHead; bip: Bip; setBip: (b: Bip) => void; save: (b: Bip) => Promise<void>; tier: string;
}) {
    const store = useStore(bip, setBip, "profile");
    const cur = store.cur;
    const [previousProfile, setPreviousProfile] = useState("");
    const [previousDraft, setPreviousDraft] = useState<ReturnType<typeof buildProfileDraft> | null>(null);
    const [appliedCount, setAppliedCount] = useState(0);
    const [aiStatus, setAiStatus] = useState("");
    const [aiLoading, setAiLoading] = useState(false);
    const pending = React.useRef<AbortController | null>(null);
    useEffect(() => () => pending.current?.abort(), []);
    const resetSuggestions = () => {
        pending.current?.abort();
        setPreviousDraft(null);
        setAiStatus("");
        setAiLoading(false);
    };

    const set = (patch: Record<string, string>) => store.set(patch);
    // 예전 '의사소통' 칸(comm)은 학습면에 합쳐 보여 주고, 고치면 학습면으로 옮긴다.
    const val = (f: string) => prose(f === "learning" ? [cur.learning, cur.comm].map(x => (x || "").trim()).filter(Boolean).join("\n") : cur[f] || "");
    const setVal = (f: string, v: string) => set(f === "learning" ? { learning: v, comm: "" } : { [f]: v });
    const showPreviousDraft = async () => {
        const result = buildProfileDraft(previousProfile);
        const patch = Object.fromEntries(Object.entries(result.draft).filter(([field]) => !val(field).trim()));
        const count = Object.keys(patch).length;
        if (patch.learning) patch.comm = "";
        if (count) set(patch);
        setAppliedCount(count);
        setPreviousDraft(result);
        const sentences = [...new Set([...Object.values(result.sections).flat(), ...result.unclassified])];
        if (!sentences.length) {
            setAiStatus("분석할 문장이 없습니다. 식별 정보를 제외한 관찰 문장을 붙여넣으세요.");
            return;
        }
        pending.current?.abort();
        const controller = new AbortController();
        pending.current = controller;
        setAiStatus("");
        setAiLoading(true);
        try {
            const areas = CHECKLIST_DOMAINS.map(domain => ({
                label: PROFILE_ROWS.find(([, field]) => field === domain.section)?.[0] + " / " + domain.label,
                options: domain.options,
            }));
            const { data } = await axios.post<{ matches: { sentence: number; area: number; options: number[]; review_options?: number[] }[] }>(
                `${API_BASE_URL}/api/v1/bip/students/${encodeURIComponent(head.code)}/profile-checklist-recommendations`,
                { sentences, areas }, { signal: controller.signal, timeout: 210000 },
            );
            if (controller.signal.aborted) return;
            const checklist = data.matches.flatMap(match => {
                const domain = CHECKLIST_DOMAINS[match.area];
                const text = sentences[match.sentence];
                if (!domain || !text) return [];
                const label = domain.label.replace(/^\d+\.\s*/, "");
                const confirmed = match.options.map(index => domain.options[index]).filter(Boolean);
                const review = (match.review_options || []).map(index => domain.options[index]).filter(Boolean);
                const options = [...confirmed, ...review];
                return (options.length ? options : [undefined]).map(option => {
                    const tentative = option !== undefined && review.includes(option);
                    return {
                        field: domain.section, domainKey: domain.key, option, text, tentative,
                        label: option ? label + " · " + option + (tentative ? " (검토 후보)" : "") : label,
                    };
                });
            });
            const merged = [...checklist, ...result.checklist];
            setPreviousDraft({ ...result, checklist: merged });
            const areasFound = new Set(merged.map(item => item.domainKey)).size;
            const buttonsFound = new Set(merged.filter(item => item.option).map(item => itemKey(item.domainKey, item.option!))).size;
            const prefix = checklist.length ? "AI·기록 기반 추천" : "기록 기반 추천";
            setAiStatus(areasFound
                ? `${prefix} 영역 ${areasFound}개, 버튼 후보 ${buttonsFound}개를 아래 체크리스트에 표시했습니다.`
                : "관찰 내용과 연결되는 체크리스트 후보를 찾지 못했습니다.");
        } catch (error) {
            if (!controller.signal.aborted) {
                const detail = axios.isAxiosError(error) ? error.response?.data?.detail : undefined;
                setAiStatus(result.checklist.length
                    ? "기록 기반 추천을 표시했습니다. AI 추천은 불러오지 못했습니다."
                    : typeof detail === "string" ? detail : "AI 추천을 불러오지 못했습니다. 다시 시도하세요.");
            }
        } finally {
            if (!controller.signal.aborted) setAiLoading(false);
        }
    };
    const recommendations = useMemo(() => {
        if (!previousDraft) return {};
        return Object.fromEntries(PROFILE_ROWS.map(([, field]) => {
            const grouped = new Map<string, string[]>();
            const seen = new Set<string>();
            for (const item of previousDraft.checklist) {
                if (item.field !== field) continue;
                const items = grouped.get(item.label) || [];
                if (!items.includes(item.text)) grouped.set(item.label, [...items, item.text]);
                seen.add(item.text);
            }
            const quotes = (previousDraft.sections[field] || []).filter(text => !seen.has(text));
            if (quotes.length) grouped.set("전년도 기록에서 고른 문장", quotes);
            const groups: BankGroup[] = [...grouped].map(([group, items]) => ({ group, items }));
            return [field, groups];
        }));
    }, [previousDraft]);
    const flags = (cur.flags || "").split(", ").filter(Boolean);
    const toggleFlag = (x: string) => {
        const on = flags.includes(x);
        const nextFlags = PROFILE_FLAGS.filter(f => (on ? flags.filter(v => v !== x) : [...flags, x]).includes(f)).join(", ");
        const sentence = PROFILE_FLAG_SENTENCES[x];
        let nextGuide = val("guide");
        if (sentence) {
            if (!on && !nextGuide.includes(sentence)) nextGuide = cleanJoin(nextGuide, sentence);
            else if (on && nextGuide.includes(sentence)) nextGuide = cleanRemove(nextGuide, sentence);
        }
        set({ flags: nextFlags, guide: nextGuide });
    };
    const dateVal = cur.date || today();
    const author = cur.author ?? bip.Teacher ?? "";
    const metaEdit: [string, React.ReactNode][] = [["작성일", <Inp key="dt" type="date" value={dateVal} onChange={v => set({ date: v })} />]];
    const printMeta: [string, string][] = [["작성일", kDate(dateVal)]];
    const pbs = pbsSupportText(tier, bip);
    const flagLine = flags.length ? `꼭 알아 둘 점: ${flags.map(x => `■ ${x}`).join("  ")}` : "";
    // 4개 칸 전체의 선택된 체크리스트 항목 ID 집합(영역·칸 교차 상반/추천 판정용)
    const allPickedIds = useMemo(() => {
        const s = new Set<string>();
        const sectionText: Record<string, string> = {
            learning: val("learning"),
            life: val("life"),
            health: val("health"),
            guide: val("guide"),
        };
        CHECKLIST_DOMAINS.forEach(dom => {
            const t = sectionText[dom.section] || "";
            if (!t) return;
            dom.options.forEach(opt => {
                const variants = CHECKLIST_SENTENCE_BANK[dom.key]?.[opt] || [];
                if (variants.some(v => t.includes(v))) s.add(itemKey(dom.key, opt));
            });
        });
        return s;
    }, [cur.learning, cur.comm, cur.life, cur.health, cur.guide]);
    const suggestedDomains = new Set(previousDraft?.checklist.map(item => item.domainKey));
    const suggestedOptions = new Map<string, string[]>();
    const suggestedIds = new Map<string, { text: string; tentative?: boolean }>();
    for (const item of previousDraft?.checklist || []) {
        if (!item.option) continue;
        const { domainKey, option } = item;
        const selected = CHECKLIST_DOMAINS.find(domain => domain.key === domainKey)?.options
            .filter(candidate => allPickedIds.has(itemKey(domainKey, candidate))) || [];
        if (getOptionRelation(domainKey, option, selected, allPickedIds) === "conflicting") continue;
        const id = itemKey(domainKey, option);
        const existing = suggestedIds.get(id);
        if (!existing || (existing.tentative && !item.tentative)) {
            suggestedIds.set(id, { text: item.text, tentative: item.tentative });
        }
        if (!item.tentative) suggestedOptions.set(domainKey, [...(suggestedOptions.get(domainKey) || []), option]);
    }
    const sections: [string, React.ReactNode][] = [
        ["경은PBS 지원 단계", <div key="pbs" style={{ whiteSpace: "pre-wrap" }}>{pbs}<div className="no-print" style={{ fontSize: "8pt", color: "#94a3b8" }}>자동 기입(이번 달 Tier 현황·행동중재계획)</div></div>],
        ...PROFILE_ROWS.map(([t, f, ph]): [string, React.ReactNode] => [t, <div key={f}>
            <Area value={val(f)} onChange={v => setVal(f, v)} placeholder={ph} rows={3} />
            <ProfileSentencePicker
                value={val(f)}
                onChange={v => setVal(f, v)}
                groups={PROFILE_GROUPS[f] || []}
                domains={CHECKLIST_DOMAINS.filter(d => d.section === f)}
                allPickedIds={allPickedIds}
                recommendations={recommendations[f]}
                suggestedOptions={suggestedOptions}
                suggestedIds={suggestedIds}
                suggestedDomains={suggestedDomains}
            />
        </div>]),
    ];
    const printSections: [string, string][] = [
        ["경은PBS 지원 단계", pbs],
        ...PROFILE_ROWS.map(([t, f]): [string, string] => [t, f === "guide" ? [flagLine, val(f)].filter(Boolean).join("\n") : val(f)]),
    ];
    const total = PROFILE_ROWS.reduce((n, [, f]) => n + val(f).length, 0);
    return (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div style={card}>
                <div style={{ fontSize: "0.75rem", color: "#64748b", marginTop: 6 }}>
                    <b>제출 의무가 없는 작성 도우미</b>입니다. 학교 양식을 쓸 때 <b>예시 문장 고르기(경은학교 학생 이해 체크리스트)</b>에서 맞는 항목을 눌러 초안을 만들고, 미리보기에서 한글(HWPX)로 저장해 쓰면 됩니다. 전년도 자료의 비식별 문장은 초안 버튼을 눌렀을 때 체크리스트 추천에 사용합니다. <b>경은PBS 지원 단계</b>는 이번 달 Tier 현황과 행동중재계획에서 자동으로 들어갑니다. 칸마다 2~4줄이면 A4 1쪽이 됩니다(○○은 채울 자리). 인적사항(주민번호·주소·연락처)은 적지 않습니다.
                </div>
            </div>

            <section className="no-print" style={card} aria-label="전년도 자료로 초안 작성">
                <label style={{ display: "block", fontWeight: 700, marginBottom: 6 }}>
                    전년도 학생정보 및 이해자료 붙여넣기
                    <Area value={previousProfile} onChange={value => { setPreviousProfile(value); resetSuggestions(); }}
                        rows={4} placeholder="실명과 연락처를 지운 뒤, 제목 없이 문장만 붙여넣어도 됩니다." />
                </label>
                <p style={{ margin: "4px 0 8px", fontSize: "0.8rem", color: "#475569" }}>
                    실명·연락처 등 식별 정보를 지운 문장만 입력하세요. 버튼을 누르면 비식별 문장을 학교에서 설정한 AI로 보내 체크리스트 추천을 받습니다. 전년도 내용은 현재 모습과 대조해 저장하세요.
                </p>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                    <button type="button" className="btn btn-secondary" disabled={!previousProfile.trim() || aiLoading}
                        onClick={showPreviousDraft}>{aiLoading ? "AI 추천을 찾는 중…" : "초안과 예시 문장 보기"}</button>
                </div>
                {aiStatus && <p role="status" style={{ margin: "6px 0 0" }}>{aiStatus}</p>}
                {previousDraft && (
                    <div style={{ display: "grid", gap: 8, marginTop: 10 }}>
                        {previousDraft.skipped > 0 && (
                            <p role="status" style={{ margin: 0 }}>항목을 알 수 없거나 식별 정보가 포함된 {previousDraft.skipped}줄은 후보에서 제외했습니다.</p>
                        )}
                        {(Object.keys(previousDraft.draft).length > 0 || previousDraft.checklist.length > 0) && (
                            <p role="status" style={{ margin: 0 }}>
                                {appliedCount > 0 ? `빈 칸 ${appliedCount}개에 초안을 넣었습니다. ` : ""}
                                아래 표의 체크리스트에서 추천 문장을 확인하세요.
                            </p>
                        )}
                    </div>
                )}
            </section>

            <div style={{ fontSize: "0.8rem", fontWeight: 700, color: total > PROFILE_LIMIT ? "#dc2626" : "#475569" }}>
                본문 {total.toLocaleString()}자 / 권장 {PROFILE_LIMIT.toLocaleString()}자 이하{total > PROFILE_LIMIT ? " — 1쪽을 넘을 수 있습니다." : ""}
            </div>
            <div style={sheetBox}><SectionSheet heading="학생정보 및 이해자료" s={head} meta={metaEdit} sections={sections} noClass /></div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    <button className="btn btn-secondary" onClick={() => openPrint({ doc: "sections", heading: "학생정보 및 이해자료", s: head, meta: printMeta, sections: printSections, noClass: true, limit: 1 })}>🖨️ 미리보기·인쇄</button>
                    <button className="btn btn-primary" onClick={() => save({ ...bip, ProgressReport: JSON.stringify({ ...parseJson<any>(bip.ProgressReport, {}), profile: { ...cur, learning: val("learning"), comm: "", date: dateVal, author } }) })}>💾 저장</button>
                </div>
        </div>
    );
}

// 학생정보는 '- 문장' 목록이 아니라 문장을 이어 쓴 문단으로 쓴다: '-'로 시작하는 줄은 표시를 떼고 앞 줄에 이어 붙인다.
export const prose = (v: string) => v.replace(/\r/g, "").split("\n").reduce<string[]>((out, l) => {
    const m = l.match(/^\s*[-•·]\s*(.*)$/);
    if (m && out.length && out[out.length - 1].trim()) out[out.length - 1] = `${out[out.length - 1].trimEnd()} ${m[1]}`;
    else out.push(m ? m[1] : l);
    return out;
}, []).join("\n");

// 예시 문장 고르기: 체크하면 칸 끝에 문장을 이어 쓰고, 끄면 그 문장을 뺀다. 고쳐 쓴 문장은 체크가 풀린다.

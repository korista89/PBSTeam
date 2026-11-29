// 학생정보 및 이해자료 작성 도우미용 '경은학교 학생 이해 체크리스트'.
// 학습면 6 · 생활면 6 · 건강면 6 · 기타 유의사항 6 = 총 24개 영역(영역당 10~11개 선택지).
// 각 선택지마다 3가지 서술 스타일[관찰·수행형 / 지원·전략형 / 맥락·적용형]을 제공한다.
import { LEARNING_SENTENCE_BANK } from "./profileBankLearning";
import { LIFE_SENTENCE_BANK } from "./profileBankLife";
import { HEALTH_SENTENCE_BANK } from "./profileBankHealth";
import { GUIDE_SENTENCE_BANK } from "./profileBankGuide";
import { getOptionRelation as _getOptionRelation, itemKey } from "./profileBankRelations";
export { itemKey };
export type { OptionRelation } from "./profileBankRelations";

export type BankGroup = { group: string; items: string[] };
export type SentenceVariants = [string, string, string];

// 세부 예시 문장은 아래 24개 체크리스트 영역으로 통합되었다.
export const PROFILE_BANK: Record<string, BankGroup[]> = {
    learning: [],
    comm: [],
    life: [],
    health: [],
    guide: [],
};

// 하위 호환용 상수(기존 저장된 flags 읽기 및 fill() 호환)
export const PROFILE_FLAGS = [
    "뇌전증(발작)", "알레르기", "삼킴·질식 주의", "학교에서 투약", "의료적 지원(경관식·도뇨·흡인)",
    "이탈·배회", "이식(먹을 수 없는 것 먹기)", "자해", "타해", "낙상·보행 보조",
    "용변 지원(같은 성별 어른)", "AAC·그림카드 사용", "감각 민감(소리·촉각)",
];

export const PROFILE_FLAG_SENTENCES: Record<string, string> = {};

export type ChecklistDomain = {
    key: string;
    label: string;
    section: "learning" | "life" | "health" | "guide";
    options: string[];
};

export const CHECKLIST_SENTENCE_BANK: Record<string, Record<string, SentenceVariants>> = {
    ...LEARNING_SENTENCE_BANK,
    ...LIFE_SENTENCE_BANK,
    ...HEALTH_SENTENCE_BANK,
    ...GUIDE_SENTENCE_BANK,
};

const opts = (key: string) => Object.keys(CHECKLIST_SENTENCE_BANK[key] || {});

export const CHECKLIST_DOMAINS: ChecklistDomain[] = [
    // ── 학습면 (6개 영역) ─────────────────────────────────────────────
    { key: "comm_expr", label: "1. 의사소통 표현", section: "learning", options: opts("comm_expr") },
    { key: "comm_comp", label: "2. 의사소통 이해·지시 수행", section: "learning", options: opts("comm_comp") },
    { key: "literacy", label: "3. 읽기·쓰기(문해)", section: "learning", options: opts("literacy") },
    { key: "cognition_func", label: "4. 수·인지·생활기능", section: "learning", options: opts("cognition_func") },
    { key: "engagement_prompt", label: "5. 수업 참여·착석·촉구 수준", section: "learning", options: opts("engagement_prompt") },
    { key: "learning_strength", label: "6. 학습 강점·선호 활동", section: "learning", options: opts("learning_strength") },

    // ── 생활면 (6개 영역) ─────────────────────────────────────────────
    { key: "meal", label: "1. 식사·급식", section: "life", options: opts("meal") },
    { key: "toileting", label: "2. 용변·위생 관리", section: "life", options: opts("toileting") },
    { key: "dressing_tidy", label: "3. 착탈의·개인 물품 정리", section: "life", options: opts("dressing_tidy") },
    { key: "mobility_commute", label: "4. 이동·등하교·인계", section: "life", options: opts("mobility_commute") },
    { key: "social", label: "5. 또래·교사 관계·사회성", section: "life", options: opts("social") },
    { key: "routine", label: "6. 교실 일과·생활 습관", section: "life", options: opts("routine") },

    // ── 건강면 (6개 영역) ─────────────────────────────────────────────
    { key: "health_general", label: "1. 전반적 건강·체력·컨디션", section: "health", options: opts("health_general") },
    { key: "medication", label: "2. 복약·투약 관리", section: "health", options: opts("medication") },
    { key: "emergency", label: "3. 발작·질환·응급 대처", section: "health", options: opts("emergency") },
    { key: "medical_support", label: "4. 의료적 지원", section: "health", options: opts("medical_support") },
    { key: "devices", label: "5. 보장구·보조 기구 관리", section: "health", options: opts("devices") },
    { key: "allergy_sensory", label: "6. 알레르기·감각 민감성", section: "health", options: opts("allergy_sensory") },

    // ── 기타 유의사항 (6개 영역) ──────────────────────────────────────
    { key: "reinforcer", label: "1. 선호·강화제·동기유발", section: "guide", options: opts("reinforcer") },
    { key: "teaching_env", label: "2. 효과적인 지도·환경 구조화", section: "guide", options: opts("teaching_env") },
    { key: "calming", label: "3. 정서·전환·안정 지원", section: "guide", options: opts("calming") },
    { key: "safety_behavior", label: "4. 위기행동·안전 핵심 유의 (간략)", section: "guide", options: opts("safety_behavior") },
    { key: "school_collab", label: "5. 교내 지원 인력·부서 연계", section: "guide", options: opts("school_collab") },
    { key: "family_collab", label: "6. 가정 소통·보호자 협력", section: "guide", options: opts("family_collab") },
];

const MUTUAL_EXCLUSION_PAIRS: Record<string, [string, string][]> = {
    comm_expr: [
        ["문장 구어로 의사 표현 가능", "발성·시선 맞춤·표정으로 반응"],
        ["문장 구어로 의사 표현 가능", "포인팅·손 이끌기로 요구 표현"],
    ],
    comm_comp: [
        ["대부분의 구두 지시 이해·수행", "상황·또래 행동 단서 보고 따름"],
        ["2단계 이상 연속 지시 수행", "상황·또래 행동 단서 보고 따름"],
    ],
    literacy: [
        ["짧은 글 읽고 중심 내용 이해", "문자 인식 어려움(실물·시각 중심)"],
        ["짧은 글 읽고 중심 내용 이해", "선 긋기·끼적이기 수준"],
        ["짧은 글 읽고 중심 내용 이해", "도움 받아 쓰기 도구 쥐고 그리기"],
        ["자기 이름·친숙한 낱말 읽기·쓰기", "문자 인식 어려움(실물·시각 중심)"],
    ],
    engagement_prompt: [
        ["촉구 없이 독립 수행 가능", "부분 신체 촉구(손목·팔꿈치) 필요"],
        ["촉구 없이 독립 수행 가능", "전체 신체 촉구(손잡아 돕기) 필요"],
        ["15분 이상 안정적 착석·참여", "3~5분 짧은 과제 후 휴식 필요"],
    ],
    meal: [
        ["편식 없이 급식을 골고루 먹음", "편식 있음(선호 음식 위주 섭취)"],
        ["숟가락·포크 독립 사용", "손 주로 사용·식사 도구 지도 중"],
        ["급하게 먹음(한 입 양·속도 조절)", "식사 시간 오래 걸림(여유 필요)"],
    ],
    toileting: [
        ["화장실 독립 이용(배변·뒤처리)", "기저귀 사용(정기 확인·교체)"],
        ["화장실 독립 이용(배변·뒤처리)", "소변 독립·대변 뒤처리 지원 필요"],
        ["손 씻기·양치하기 스스로 수행", "손 씻기·양치 시 단계별 안내 필요"],
    ],
    dressing_tidy: [
        ["겉옷·신발 착탈의 독립 수행", "단추·지퍼·끈 묶기 등 부분 도움"],
    ],
    mobility_commute: [
        ["혼자 걷기·계단 이용 안정적", "낙상·보행 보조(계단 손잡이·동행)"],
        ["혼자 걷기·계단 이용 안정적", "휠체어·워커 이용해 이동"],
    ],
    social: [
        ["또래와 잘 어울리며 규칙·차례 지킴", "1:1 교사 상호작용 중심 참여"],
        ["교사·또래 신체 접촉 선호(거리 지도)", "타인 신체 접촉 거부(개인 공간 배려)"],
    ],
    health_general: [
        ["전반적 건강 양호·특이사항 없음", "체력 약해 피로도 수시 관찰 필요"],
        ["비만·체중 관리(가정 연계 식단)", "저체중·식욕 저하로 영양 관찰"],
        ["아픔을 손으로 가리켜 알릴 수 있음", "아픔 표현 어려워 표정·행동 관찰"],
    ],
    medication: [
        ["현재 복용하는 약물 없음", "가정 내 정기 약물 복용 중"],
        ["현재 복용하는 약물 없음", "학교에서 투약(투약의뢰서 확인)"],
        ["현재 복용하는 약물 없음", "필요 시(PRN) 투약 약물 있음"],
        ["현재 복용하는 약물 없음", "뇌전증 관련 정기 약물 복용 중"],
        ["현재 복용하는 약물 없음", "정신건강의학과 약 복용 중"],
    ],
    medical_support: [
        ["의료적 지원 해당 사항 없음", "의료적 지원(경관식·도뇨·흡인 등 협의)"],
        ["의료적 지원 해당 사항 없음", "경관식(위루관) 보건교사 지원"],
        ["의료적 지원 해당 사항 없음", "청결간헐도뇨(CIC) 지원 필요"],
        ["의료적 지원 해당 사항 없음", "가래 흡인(석션) 보건교사 연계"],
    ],
    devices: [
        ["사용 중인 보장구 없음", "안경 착용(파손·분실 관리)"],
        ["사용 중인 보장구 없음", "보청기·인공와우 착용(배터리 점검)"],
        ["사용 중인 보장구 없음", "수동·전동 휠체어(잠금·안전벨트 점검)"],
        ["사용 중인 보장구 없음", "워커·보행기·지팡이(안전 점검)"],
        ["사용 중인 보장구 없음", "하지·상지 보조기(AFO 등 피부 눌림 확인)"],
    ],
    allergy_sensory: [
        ["확인된 알레르기·감각 민감성 없음", "식품·접촉 알레르기 주의(섭취·접촉 차단)"],
        ["확인된 알레르기·감각 민감성 없음", "환경 알레르기(꽃가루·먼지·동물 털)"],
        ["확인된 알레르기·감각 민감성 없음", "감각 민감(큰 소리·벨소리·소음)"],
        ["확인된 알레르기·감각 민감성 없음", "감각 민감(촉각·특정 옷·물감 재질)"],
    ],
};

export function isOptionConflicting(domKey: string, opt: string, picked: string[]): boolean {
    if (!picked || picked.length === 0) return false;
    if (picked.includes(opt)) return false;
    if (picked.includes("미확인") && opt !== "미확인") return true;
    if (opt === "미확인" && picked.length > 0) return true;
    const pairs = MUTUAL_EXCLUSION_PAIRS[domKey] || [];
    return pairs.some(([a, b]) => (a === opt && picked.includes(b)) || (b === opt && picked.includes(a)));
}

export function getOptionRelation(domKey: string, opt: string, pickedInDomain: string[], allPickedIds: Set<string>) {
    return _getOptionRelation(domKey, opt, pickedInDomain, allPickedIds, isOptionConflicting);
}

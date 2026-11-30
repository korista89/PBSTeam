import { CHECKLIST_DOMAINS, CHECKLIST_SENTENCE_BANK } from "./profileBank";

const HEADINGS: Record<string, string> = {
    학습면: "learning", 의사소통: "learning", 생활면: "life",
    건강면: "health", "기타 유의사항": "guide", 유의사항: "guide",
};
const HEADING = /^(?:[0-9]+[.)]\s*|[①-⑳]\s*)?(기타\s*유의사항|유의사항|의사소통|학습\s*면|생활\s*면|건강\s*면)(?:\s*\([^)]*\))?(?:\s*[:：|]\s*|\s+|$)(.*)$/;
const METADATA = /^(?:(?:성명|학생명|이름|학생코드|학급|학년|작성자|작성일|인계 교사|인수 교사|생년월일|주소|연락처|주민등록번호|보호자\s*(?:이름|성명))(?:\s*[:：|]|\s+|$)|경은PBS 지원 단계|표적행동\s*[:：]|학생정보\s*및\s*이해자료)/;
const METADATA_LABEL = /^(?:성명|학생명|이름|학생코드|학급|학년|작성자|작성일|인계 교사|인수 교사|생년월일|주소|연락처|주민등록번호|보호자\s*(?:이름|성명))\s*[:：|]?$/;
const IDENTIFIERS = /(?:주민등록번호|휴대전화|연락처|주소|생년월일)\s*[:：]|\b\d{6}[- ]?[1-8]\d{6}\b|\b01[016789][- ]?\d{3,4}[- ]?\d{4}\b/;

// 영역 힌트는 원문을 보여 준다. 수행 수준이나 지원 정도는 단어만으로 판단하지 않는다.
const DOMAIN_TERMS: Record<string, RegExp> = {
    comm_expr: /AAC|그림\s*카드|몸짓|말로|낱말|의사소통/i,
    comm_comp: /지시|안내를 듣|이해함/,
    literacy: /글자|글씨|낱말을 읽|쓰기|이름을 쓰/,
    cognition_func: /숫자|개수|분류|짝을 맞/,
    engagement_prompt: /착석|촉구|수업.{0,18}(참여|반응)|학습\s*지속|반복.{0,20}(활동|과제)|집중|과제.{0,15}수행/,
    learning_strength: /선호|좋아하|즐겨|호기심|학업.{0,12}성취|색칠하기/,
    meal: /급식|식사|숟가락|젓가락|편식|반찬|배식/,
    toileting: /화장실|용변|배변|대변|소변|뒤처리|손 씻/,
    dressing_tidy: /옷을|신발|소지품|정리함/,
    mobility_commute: /이동|등교|하교|통학/,
    social: /또래|친구|교사에게/,
    routine: /일과|일정표|차례를 기다|일상 장면/,
    health_general: /피곤|피로|컨디션|수술|병력|소화|수면/,
    medication: /복약|투약/,
    emergency: /발작|응급/,
    devices: /보장구|휠체어|보조기/,
    allergy_sensory: /알레르기|감각|소음/,
    reinforcer: /강화|선호|좋아하|높은 관심/,
    teaching_env: /시각.{0,5}(?:자료|일과표|일정표)|구조화|시범|한 번에 한 가지|지속적인 지도/,
    calming: /전환|안정|쉬는 시간/,
    family_collab: /가정과|보호자와/,
};

const normalizeMatch = (text: string) => text.normalize("NFKC").replace(/[\s.!?。]/g, "");
const OPTION_EVIDENCE: Record<string, RegExp> = {
    "AAC·그림카드(PECS) 사용": /^(?:AAC|PECS|그림\s*카드)(?:로|를\s*(?:사용해|사용하여|활용해|활용하여|전달해))\s*(?:요청|요구|표현|의사소통)(?:을|를)?\s*(?:함|한다|했음|하였음)[.!]?$/i,
    "촉구 없이 독립 수행 가능": /^촉구\s*없이\s*(?:독립적으로|스스로)\s*수행(?:함|한다|했음)[.!]?$/,
};

// 관찰과 직접 대응하는 버튼만 후보로 연결한다. 제목 없는 기록에도 같은 규칙을 적용한다.
const OBSERVED_OPTIONS: Record<string, RegExp> = {
    "편식 있음(선호 음식 위주 섭취)": /편식(?:이|은)?\s*(?:있|심|나타|하는)|(?:밥|음식|반찬)[^.!?]{0,12}만\s*(?:먹|섭취)/,
    "정해진 간격(○○분) 화장실 안내": /(?:정해진\s*(?:시각|시간|간격)|일과표|[0-9]+교시)[^.!?]{0,48}화장실[^.!?]{0,30}(?:안내|지도|가도록)/,
    "시각 일과표로 하루 흐름 안내": /시각(?:적)?\s*(?:일과표|일정표)[^.!?]{0,45}(?:따라|안내|지도)/,
};

export function buildProfileDraft(source: string, unheadedField = "") {
    const sections: Record<string, string[]> = {};
    let field = unheadedField;
    let skipMetadataValue = false;
    let skipped = 0;
    const unclassified: string[] = [];
    for (const part of source.split(/[\r\n\t]+/)) {
        let line = part.trim().replace(/^[-•·]\s*/, "");
        if (!line) continue;
        if (METADATA.test(line)) {
            field = "";
            skipMetadataValue = METADATA_LABEL.test(line);
            continue;
        }
        const heading = line.match(HEADING);
        if (skipMetadataValue && !heading) {
            skipMetadataValue = false;
            continue;
        }
        skipMetadataValue = false;
        if (heading) {
            field = HEADINGS[heading[1].replace(/\s+/g, "")] || HEADINGS[heading[1].replace(/\s+/g, " ")];
            line = heading[2].trim().replace(/^[-•·]\s*/, "");
        }
        if (!line) continue;
        if (IDENTIFIERS.test(line)) {
            skipped++;
            continue;
        }
        const phrases = line.split(/(?<=[.!?。])\s+/).map(text => text.trim()).filter(Boolean);
        const items = field ? (sections[field] ||= []) : unclassified;
        for (const phrase of phrases) {
            if (!items.includes(phrase)) items.push(phrase);
        }
    }

    const draft = Object.fromEntries(Object.entries(sections).map(([key, lines]) => [key, lines.slice(0, 2).join(" ")]));
    const checklist = CHECKLIST_DOMAINS.flatMap<{ field: string; label: string; text: string; domainKey: string; option?: string; tentative?: boolean }>(domain => {
        const ownLines = sections[domain.section] || [];
        const lines = [...new Set([...ownLines, ...unclassified])];
        const label = domain.label.replace(/^\d+\.\s*/, "");
        const exact = domain.options.flatMap(option => {
            if (option === "미확인") return [];
            const variants = CHECKLIST_SENTENCE_BANK[domain.key]?.[option] || [];
            const labels = new Set([option, ...variants].map(normalizeMatch));
            const match = lines.find(line => labels.has(normalizeMatch(line)) || OPTION_EVIDENCE[option]?.test(line));
            if (match) return [{ field: domain.section, label: label + " · " + option, text: match, domainKey: domain.key, option }];
            const observation = OBSERVED_OPTIONS[option] && lines.find(line => OBSERVED_OPTIONS[option].test(line)
                && !/편식(?:이|은)?\s*(?:없|하지 않)|화장실[^.!?]{0,14}(?:안내하지 않|지도가 필요 없)/.test(line));
            return observation ? [{ field: domain.section, label: label + " · " + option, text: observation, domainKey: domain.key, option, tentative: true }] : [];
        });
        if (exact.length) return exact;
        const terms = DOMAIN_TERMS[domain.key];
        const clue = terms && lines.find(line => terms.test(line));
        return clue ? [{ field: domain.section, label, text: clue, domainKey: domain.key, option: undefined }] : [];
    });
    return { draft, sections, checklist, skipped, unclassified };
}

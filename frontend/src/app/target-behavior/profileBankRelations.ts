// 경은학교 학생 이해 체크리스트 — 전 영역 교차 상반(붉은색: 동시 해당 불가) 및 교차 추천(푸른색: 연관 추천) 규칙.
// ItemId 형식: "${domKey}::${opt}"

export type ItemId = string;
export const itemKey = (domKey: string, opt: string): ItemId => `${domKey}::${opt}`;

// 같은 영역·다른 영역·다른 칸을 통틀어 동시에 해당할 수 없는 상반 쌍 (양방향 적용)
export const CROSS_EXCLUSION_PAIRS: [ItemId, ItemId][] = [
    // ── 학습면 내부 교차 상반 ──
    ["comm_expr::문장 구어로 의사 표현 가능", "comm_comp::상황·또래 행동 단서 보고 따름"],
    ["comm_expr::문장 구어로 의사 표현 가능", "comm_comp::예/아니요 비일관(양자택일 확인 필요)"],
    ["comm_expr::문장 구어로 의사 표현 가능", "literacy::문자 인식 어려움(실물·시각 중심)"],
    ["comm_expr::발성·시선 맞춤·표정으로 반응", "comm_comp::대부분의 구두 지시 이해·수행"],
    ["comm_expr::발성·시선 맞춤·표정으로 반응", "comm_comp::2단계 이상 연속 지시 수행"],
    ["comm_expr::발성·시선 맞춤·표정으로 반응", "literacy::짧은 글 읽고 중심 내용 이해"],
    ["comm_expr::발성·시선 맞춤·표정으로 반응", "literacy::자신의 생각을 짧은 문장으로 쓰기"],
    ["comm_expr::발성·시선 맞춤·표정으로 반응", "cognition_func::간단한 사칙연산·거스름돈 계산"],
    ["comm_expr::예/아니요 일관된 표현 가능", "comm_comp::예/아니요 비일관(양자택일 확인 필요)"],
    ["comm_comp::대부분의 구두 지시 이해·수행", "engagement_prompt::전체 신체 촉구(손잡아 돕기) 필요"],
    ["literacy::짧은 글 읽고 중심 내용 이해", "comm_comp::상황·또래 행동 단서 보고 따름"],
    ["literacy::짧은 글 읽고 중심 내용 이해", "engagement_prompt::전체 신체 촉구(손잡아 돕기) 필요"],
    ["literacy::문자 인식 어려움(실물·시각 중심)", "cognition_func::간단한 사칙연산·거스름돈 계산"],
    ["engagement_prompt::촉구 없이 독립 수행 가능", "comm_comp::상황·또래 행동 단서 보고 따름"],
    ["engagement_prompt::전체 신체 촉구(손잡아 돕기) 필요", "cognition_func::간단한 사칙연산·거스름돈 계산"],
    ["engagement_prompt::전체 신체 촉구(손잡아 돕기) 필요", "cognition_func::사진 순서표 보고 작업 독립 수행"],

    // ── 학습면 ↔ 생활면·건강면 교차 상반 ──
    ["comm_expr::문장 구어로 의사 표현 가능", "health_general::아픔 표현 어려워 표정·행동 관찰"],
    ["comm_expr::발성·시선 맞춤·표정으로 반응", "mobility_commute::대중교통 독립 이용 가능"],
    ["engagement_prompt::전체 신체 촉구(손잡아 돕기) 필요", "meal::숟가락·포크 독립 사용"],
    ["engagement_prompt::전체 신체 촉구(손잡아 돕기) 필요", "toileting::화장실 독립 이용(배변·뒤처리)"],
    ["engagement_prompt::전체 신체 촉구(손잡아 돕기) 필요", "dressing_tidy::겉옷·신발 착탈의 독립 수행"],

    // ── 생활면 내부 교차 상반 ──
    ["mobility_commute::혼자 걷기·계단 이용 안정적", "mobility_commute::휠체어·워커 이용해 이동"],
    ["mobility_commute::휠체어·워커 이용해 이동", "mobility_commute::대중교통 독립 이용 가능"],
    ["social::또래와 잘 어울리며 규칙·차례 지킴", "social::혼자 놀이 선호(다가오면 수용)"],
    ["routine::하루 일과 인지·스스로 따름", "routine::하교 준비·줄 서기 안내 필요"],

    // ── 생활면 ↔ 건강면 교차 상반 ──
    ["mobility_commute::혼자 걷기·계단 이용 안정적", "devices::수동·전동 휠체어(잠금·안전벨트 점검)"],
    ["mobility_commute::혼자 걷기·계단 이용 안정적", "devices::워커·보행기·지팡이(안전 점검)"],
    ["mobility_commute::휠체어·워커 이용해 이동", "devices::사용 중인 보장구 없음"],
    ["meal::편식 없이 급식을 골고루 먹음", "health_general::저체중·식욕 저하로 영양 관찰"],

    // ── 건강면 내부 교차 상반 ──
    ["health_general::전반적 건강 양호·특이사항 없음", "emergency::뇌전증(발작) 이력(피로 시 소발작 주의)"],
    ["health_general::전반적 건강 양호·특이사항 없음", "medical_support::경관식(위루관) 보건교사 지원"],
    ["health_general::전반적 건강 양호·특이사항 없음", "medical_support::청결간헐도뇨(CIC) 지원 필요"],
    ["health_general::전반적 건강 양호·특이사항 없음", "medical_support::가래 흡인(석션) 보건교사 연계"],
    ["health_general::전반적 건강 양호·특이사항 없음", "medical_support::혈당 측정·인슐린 등 당뇨 관리"],
    ["health_general::전반적 건강 양호·특이사항 없음", "medical_support::정기 병원 진료로 조퇴·결석 잦음"],
    ["medication::현재 복용하는 약물 없음", "emergency::보건실에 응급 약(○○) 보관 중"],
    ["allergy_sensory::확인된 알레르기·감각 민감성 없음", "emergency::알레르기 이상 반응 시 보건교사 즉시 알림"],
    ["allergy_sensory::확인된 알레르기·감각 민감성 없음", "emergency::중증 알레르기(에피펜 등) 응급 지침"],
    ["allergy_sensory::확인된 알레르기·감각 민감성 없음", "meal::급식실 소음 힘듦(선식사·분리 배려)"],
];

// 하나를 선택하면 같은 영역·다른 영역·다른 칸의 연관 항목을 푸른색으로 추천 (단방향)
export const RECOMMEND_RULES: Record<ItemId, ItemId[]> = {
    // ── 학습면 (6개 영역 전반) ──
    "comm_expr::문장 구어로 의사 표현 가능": [
        "comm_comp::대부분의 구두 지시 이해·수행",
        "comm_comp::2단계 이상 연속 지시 수행",
        "literacy::짧은 글 읽고 중심 내용 이해",
        "literacy::자신의 생각을 짧은 문장으로 쓰기",
        "social::또래와 잘 어울리며 규칙·차례 지킴",
    ],
    "comm_expr::낱말·짧은 구어(2~3어절) 사용": [
        "comm_comp::1단계 단순 언어 지시 이해",
        "comm_comp::그림·사진 등 시각 단서 병행 시 이해",
        "literacy::자기 이름·친숙한 낱말 읽기·쓰기",
        "teaching_env::짧고 분명한 1단계 긍정 지시",
    ],
    "comm_expr::단음절 발화·몸짓 병행": [
        "comm_comp::그림·사진 등 시각 단서 병행 시 이해",
        "comm_comp::교사 시범(모델링) 관찰 후 모방",
        "teaching_env::'먼저-다음' 시각 보드 활용",
    ],
    "comm_expr::AAC·그림카드(PECS) 사용": [
        "comm_comp::그림·사진 등 시각 단서 병행 시 이해",
        "teaching_env::'먼저-다음' 시각 보드 활용",
        "teaching_env::시각 일과표로 하루 흐름 안내",
        "school_collab::통합학급·전담 교사와 지도 원칙 공유",
        "family_collab::가정과 동일한 보상·규칙 일관 적용",
    ],
    "comm_expr::사진·상징 보드로 선택 표현": [
        "comm_comp::그림·사진 등 시각 단서 병행 시 이해",
        "literacy::그림·상징·사진 변별 및 짝짓기",
        "teaching_env::'먼저-다음' 시각 보드 활용",
        "reinforcer::선택권(2지선다) 제공 시 참여 향상",
    ],
    "comm_expr::포인팅·손 이끌기로 요구 표현": [
        "comm_comp::그림·사진 등 시각 단서 병행 시 이해",
        "comm_comp::교사 시범(모델링) 관찰 후 모방",
        "engagement_prompt::제스처·포인팅 촉구로 수행",
    ],
    "comm_expr::발성·시선 맞춤·표정으로 반응": [
        "comm_comp::이름 호명 시 시선·착석 반응",
        "comm_comp::상황·또래 행동 단서 보고 따름",
        "literacy::문자 인식 어려움(실물·시각 중심)",
        "engagement_prompt::부분 신체 촉구(손목·팔꿈치) 필요",
        "health_general::아픔 표현 어려워 표정·행동 관찰",
    ],
    "comm_comp::대부분의 구두 지시 이해·수행": [
        "comm_comp::2단계 이상 연속 지시 수행",
        "engagement_prompt::촉구 없이 독립 수행 가능",
        "routine::하루 일과 인지·스스로 따름",
    ],
    "comm_comp::1단계 단순 언어 지시 이해": [
        "teaching_env::짧고 분명한 1단계 긍정 지시",
        "teaching_env::지시 후 충분한 반응 대기 시간 제공",
    ],
    "comm_comp::그림·사진 등 시각 단서 병행 시 이해": [
        "cognition_func::사진 순서표 보고 작업 독립 수행",
        "teaching_env::시각 일과표로 하루 흐름 안내",
        "teaching_env::'먼저-다음' 시각 보드 활용",
    ],
    "comm_comp::예/아니요 비일관(양자택일 확인 필요)": [
        "reinforcer::선택권(2지선다) 제공 시 참여 향상",
        "comm_expr::사진·상징 보드로 선택 표현",
    ],
    "literacy::짧은 글 읽고 중심 내용 이해": [
        "literacy::자신의 생각을 짧은 문장으로 쓰기",
        "cognition_func::간단한 사칙연산·거스름돈 계산",
        "engagement_prompt::15분 이상 안정적 착석·참여",
    ],
    "literacy::자기 이름·친숙한 낱말 읽기·쓰기": [
        "cognition_func::○○까지 수 세기·읽기 가능",
        "cognition_func::시계 보기·날짜 등 생활 수 개념",
    ],
    "literacy::그림·상징·사진 변별 및 짝짓기": [
        "cognition_func::사진 순서표 보고 작업 독립 수행",
        "teaching_env::시각 일과표로 하루 흐름 안내",
    ],
    "literacy::문자 인식 어려움(실물·시각 중심)": [
        "comm_comp::그림·사진 등 시각 단서 병행 시 이해",
        "comm_comp::교사 시범(모델링) 관찰 후 모방",
        "cognition_func::사진 순서표 보고 작업 독립 수행",
        "learning_strength::촉각·감각 탐색 활동 참여 양호",
    ],
    "cognition_func::간단한 사칙연산·거스름돈 계산": [
        "cognition_func::시계 보기·날짜 등 생활 수 개념",
        "mobility_commute::대중교통 독립 이용 가능",
    ],
    "cognition_func::사진 순서표 보고 작업 독립 수행": [
        "cognition_func::분리수거·청소·포장 등 단순 작업",
        "dressing_tidy::시각 표시 있으면 정리 수행",
        "teaching_env::시각 일과표로 하루 흐름 안내",
    ],
    "engagement_prompt::촉구 없이 독립 수행 가능": [
        "engagement_prompt::15분 이상 안정적 착석·참여",
        "routine::하루 일과 인지·스스로 따름",
        "dressing_tidy::자기 물건·사물함 스스로 정리",
    ],
    "engagement_prompt::부분 신체 촉구(손목·팔꿈치) 필요": [
        "engagement_prompt::1:1 개별 지도 시 과제 집중 향상",
        "devices::보조 학습 도구(굵은 필기구·스위치 등)",
    ],
    "engagement_prompt::전체 신체 촉구(손잡아 돕기) 필요": [
        "engagement_prompt::1:1 개별 지도 시 과제 집중 향상",
        "devices::보조 학습 도구(굵은 필기구·스위치 등)",
        "school_collab::특수교육실무사 식사·이동·용변 지원",
    ],
    "engagement_prompt::5~10분 단위 구조화 과제 참여": [
        "teaching_env::남은 과제량(개수·타이머) 시각화",
        "teaching_env::과제 난이도 조절·단계 분할 제시",
    ],
    "engagement_prompt::3~5분 짧은 과제 후 휴식 필요": [
        "teaching_env::남은 과제량(개수·타이머) 시각화",
        "teaching_env::과제 난이도 조절·단계 분할 제시",
        "reinforcer::선호 물건·활동(○○) 강화제 활용",
        "calming::불편·좌절 시 잠시 휴식 후 쉬운 과제 재시작",
    ],
    "learning_strength::음악·노래·율동 활동 적극 참여": [
        "reinforcer::음악·영상 시청 보상 선호",
    ],
    "learning_strength::체육·산책 등 신체활동·모방 강점": [
        "reinforcer::산책·몸 움직이기 보상 선호",
    ],
    "learning_strength::영상·태블릿 등 디지털 활동 흥미": [
        "cognition_func::태블릿·휴대전화(전화·사진·앱) 활용",
        "reinforcer::음악·영상 시청 보상 선호",
    ],

    // ── 생활면 (6개 영역 전반) ──
    "meal::삼킴·질식 주의(잘게 자르기·다짐식)": [
        "meal::급하게 먹음(한 입 양·속도 조절)",
        "school_collab::특수교육실무사 식사·이동·용변 지원",
    ],
    "meal::손 주로 사용·식사 도구 지도 중": [
        "meal::보조 식기·수정 도구 활용해 식사",
        "school_collab::특수교육실무사 식사·이동·용변 지원",
    ],
    "meal::급식실 소음 힘듦(선식사·분리 배려)": [
        "allergy_sensory::감각 민감(큰 소리·벨소리·소음)",
        "calming::시끄럽고 혼잡한 장소 사전 배려",
    ],
    "toileting::기저귀 사용(정기 확인·교체)": [
        "toileting::용변·환복 지원(같은 성별 어른)",
        "dressing_tidy::실수 대비 여벌 옷 교실 비치",
        "school_collab::특수교육실무사 식사·이동·용변 지원",
        "family_collab::생리·배변·식사 변화 가정과 수시 공유",
    ],
    "toileting::소변 독립·대변 뒤처리 지원 필요": [
        "toileting::용변·환복 지원(같은 성별 어른)",
        "dressing_tidy::실수 대비 여벌 옷 교실 비치",
        "school_collab::특수교육실무사 식사·이동·용변 지원",
    ],
    "toileting::생리 기간 위생용품 교체 지원": [
        "toileting::용변·환복 지원(같은 성별 어른)",
        "family_collab::생리·배변·식사 변화 가정과 수시 공유",
    ],
    "mobility_commute::휠체어·워커 이용해 이동": [
        "devices::수동·전동 휠체어(잠금·안전벨트 점검)",
        "devices::워커·보행기·지팡이(안전 점검)",
        "devices::자세 유지 의자·스탠더(책상 높이 맞춤)",
        "school_collab::특수교육실무사 식사·이동·용변 지원",
    ],
    "mobility_commute::낙상·보행 보조(계단 손잡이·동행)": [
        "mobility_commute::교외·복도 이동 시 밀착 동행 필요",
        "devices::안전모·보호대 등 안전 장비 착용",
        "school_collab::특수교육실무사 식사·이동·용변 지원",
    ],
    "mobility_commute::통학버스 이용 등하교": [
        "mobility_commute::통학버스 승하차 시 담당자 직접 인계",
        "school_collab::통학버스 실무사와 등하교 인계 연계",
    ],
    "social::낯선 사람·환경 적응 시간 필요": [
        "routine::낯선 행사·장소에 적응 시간 필요",
        "teaching_env::낯선 활동·일정 변경 사전 예고",
    ],
    "routine::일과 변화에 긴장하는 편": [
        "teaching_env::낯선 활동·일정 변경 사전 예고",
        "teaching_env::시각 일과표로 하루 흐름 안내",
        "teaching_env::'먼저-다음' 시각 보드 활용",
    ],
    "routine::쉬는 시간 감각·움직임 루틴 선호": [
        "calming::감각 도구(담요·눌러 주기)로 안정 지원",
        "reinforcer::산책·몸 움직이기 보상 선호",
    ],

    // ── 건강면 (6개 영역 전반) ──
    "health_general::수면 불규칙(오전 졸림·피로 잦음)": [
        "family_collab::아침 수면·복약 여부 등교 시 확인",
        "family_collab::알림장·앱으로 매일 컨디션 공유",
    ],
    "health_general::변비·복통 등으로 컨디션 기복": [
        "family_collab::생리·배변·식사 변화 가정과 수시 공유",
        "family_collab::알림장·앱으로 매일 컨디션 공유",
    ],
    "medication::학교에서 투약(투약의뢰서 확인)": [
        "medication::정해진 투약 시간 엄수 필요",
        "school_collab::보건교사와 투약·응급 절차 사전 공유",
        "family_collab::아침 수면·복약 여부 등교 시 확인",
    ],
    "medication::뇌전증 관련 정기 약물 복용 중": [
        "emergency::뇌전증(발작) 이력(피로 시 소발작 주의)",
        "school_collab::보건교사와 투약·응급 절차 사전 공유",
        "family_collab::아침 수면·복약 여부 등교 시 확인",
    ],
    "medication::정신건강의학과 약 복용 중": [
        "medication::약물 변경기 졸림·식욕 변화 관찰",
        "family_collab::아침 수면·복약 여부 등교 시 확인",
    ],
    "emergency::뇌전증(발작) 이력(피로 시 소발작 주의)": [
        "medication::뇌전증 관련 정기 약물 복용 중",
        "emergency::발작 시 옆으로 눕히고 시간 측정",
        "emergency::발작 ○분 이상 지속 시 119 신고",
        "emergency::발작 후 보건실 휴식·보호자 알림",
        "school_collab::보건교사와 투약·응급 절차 사전 공유",
    ],
    "medical_support::경관식(위루관) 보건교사 지원": [
        "medical_support::의료적 지원(경관식·도뇨·흡인 등 협의)",
        "school_collab::보건교사와 투약·응급 절차 사전 공유",
        "school_collab::대체 교사 투입 시 핵심 유의점 우선 안내",
    ],
    "medical_support::청결간헐도뇨(CIC) 지원 필요": [
        "medical_support::의료적 지원(경관식·도뇨·흡인 등 협의)",
        "school_collab::보건교사와 투약·응급 절차 사전 공유",
    ],
    "medical_support::가래 흡인(석션) 보건교사 연계": [
        "medical_support::의료적 지원(경관식·도뇨·흡인 등 협의)",
        "medical_support::산소포화도·호흡 상태 수시 관찰",
        "school_collab::보건교사와 투약·응급 절차 사전 공유",
    ],
    "allergy_sensory::식품·접촉 알레르기 주의(섭취·접촉 차단)": [
        "emergency::알레르기 이상 반응 시 보건교사 즉시 알림",
        "school_collab::보건교사와 투약·응급 절차 사전 공유",
    ],
    "allergy_sensory::감각 민감(큰 소리·벨소리·소음)": [
        "meal::급식실 소음 힘듦(선식사·분리 배려)",
        "calming::시끄럽고 혼잡한 장소 사전 배려",
        "calming::전조 시 자극 적은 조용한 공간 휴식",
    ],
    "allergy_sensory::감각 민감(촉각·특정 옷·물감 재질)": [
        "social::타인 신체 접촉 거부(개인 공간 배려)",
    ],

    // ── 기타 유의사항 (6개 영역 전반) ──
    "safety_behavior::이탈·배회 유의(출입문 관리·이동 동행)": [
        "safety_behavior::상세 내용은 행동중재계획(BIP)·인수인계서 참고",
        "mobility_commute::교외·복도 이동 시 밀착 동행 필요",
        "school_collab::대체 교사 투입 시 핵심 유의점 우선 안내",
    ],
    "safety_behavior::이식 유의(먹을 수 없는 작은 물건 정리)": [
        "safety_behavior::상세 내용은 행동중재계획(BIP)·인수인계서 참고",
        "safety_behavior::위험 인식 낮아 안전 요소 수시 확인",
    ],
    "safety_behavior::자해 유의(전조 살핌·안전 확보·BIP 대응)": [
        "safety_behavior::상세 내용은 행동중재계획(BIP)·인수인계서 참고",
        "calming::전조 신호(표정·소리·움직임) 먼저 살핌",
        "safety_behavior::위기 시 즉각 지원 인력·관리자 도움 요청",
        "school_collab::행동중재지원팀(PBST) 협의 결과 반영",
    ],
    "safety_behavior::타해 유의(또래 안전거리·흥분 시 분리)": [
        "safety_behavior::상세 내용은 행동중재계획(BIP)·인수인계서 참고",
        "calming::전조 신호(표정·소리·움직임) 먼저 살핌",
        "calming::전조 시 자극 적은 조용한 공간 휴식",
        "safety_behavior::위기 시 즉각 지원 인력·관리자 도움 요청",
        "school_collab::행동 지원 시 보조 인력과 역할 분담",
    ],
};

export type OptionRelation = "conflicting" | "recommended" | "normal";

export function getOptionRelation(
    domKey: string,
    opt: string,
    pickedInDomain: string[],
    allPickedIds: Set<ItemId>,
    isSameDomainConflicting: (domKey: string, opt: string, picked: string[]) => boolean,
): OptionRelation {
    const id = itemKey(domKey, opt);
    if (allPickedIds.has(id)) return "normal";

    // 1) 같은 영역 상반(미확인 포함) 우선 판정
    if (isSameDomainConflicting(domKey, opt, pickedInDomain)) return "conflicting";

    // 2) 전 영역 교차 상반 판정
    const crossConflict = CROSS_EXCLUSION_PAIRS.some(
        ([a, b]) => (a === id && allPickedIds.has(b)) || (b === id && allPickedIds.has(a)),
    );
    if (crossConflict) return "conflicting";

    // 3) 전 영역 교차 추천 판정 (미확인 제외)
    if (opt !== "미확인") {
        for (const pickedId of allPickedIds) {
            const recs = RECOMMEND_RULES[pickedId];
            if (recs && recs.includes(id)) return "recommended";
        }
    }

    return "normal";
}

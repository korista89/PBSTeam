"use client";

import React, { useState, useEffect } from "react";
import axios from "axios";
import { useRouter } from "next/navigation";
import { useAuth } from "../components/AuthProvider";
import { CLASS_LIST } from "../constants";
import { API_BASE_URL } from "@/app/lib/api";

// 과정부장·늘봄실장 계정(Users 시트 ID와 같아야 한다)
const STAFF_ACCOUNTS = [
    { id: "초등저학년부장", name: "초등저학년부장 (유치원·초1·초2)" },
    { id: "초등고학년부장", name: "초등고학년부장 (초3~초6)" },
    { id: "중학교부장", name: "중학교부장" },
    { id: "고등학교부장", name: "고등학교부장" },
    { id: "전공과부장", name: "전공과부장" },
    { id: "늘봄실장", name: "늘봄실장 (교내 방과후)" },
];

export default function LoginPage() {
    const router = useRouter();
    const { login } = useAuth();

    const [loginType, setLoginType] = useState<"admin" | "teacher" | "staff">("teacher");
    const [staffId, setStaffId] = useState(STAFF_ACCOUNTS[0].id);
    const [teacherList, setTeacherList] = useState<{id: string, name: string}[]>([]);
    const [selectedUserId, setSelectedUserId] = useState("");
    const [password, setPassword] = useState("");
    const [error, setError] = useState("");
    const [loading, setLoading] = useState(false);
    // 공통 임시 비밀번호 기간이 끝나면 여기서 새 비밀번호를 정한다.
    const [expired, setExpired] = useState(false);
    const [newPw, setNewPw] = useState("");
    const [newPw2, setNewPw2] = useState("");
    // 직책별 1:1 아이디(Users 시트가 원본). 못 불러오면 예전 고정 목록으로 동작한다.
    const [accounts, setAccounts] = useState<{ id: string; tab: string }[]>([]);
    const [adminId, setAdminId] = useState("admin");
    // 2027 모드: 공용 PC면 실명 매핑을 탭을 닫으면 사라지는 곳(sessionStorage)에만 둔다.
    const [zeroPii, setZeroPii] = useState(false);
    const [publicPc, setPublicPc] = useState(false);
    useEffect(() => {
        axios.get(`${API_BASE_URL}/api/v1/privacy/mode`).then(r => setZeroPii(r.data?.privacy_mode === "2027_FULL_ZERO_PII")).catch(() => { });
    }, []);
    useEffect(() => {
        axios.get(`${API_BASE_URL}/api/v1/auth/accounts`).then(r => {
            const list: { id: string; tab: string }[] = Array.isArray(r.data) ? r.data : [];
            setAccounts(list);
            const admins = list.filter(a => a.tab === "admin");
            if (admins.length) setAdminId(admins[0].id);
        }).catch(() => { });
    }, []);
    const adminAccounts = accounts.filter(a => a.tab === "admin");
    const staffAccounts = [...STAFF_ACCOUNTS, ...accounts.filter(a => a.tab === "staff" && !STAFF_ACCOUNTS.some(s => s.id === a.id)).map(a => ({ id: a.id, name: a.id }))];
    // 부담임 등 같은 학급 계정(예: "초1-1 부담임")은 담임 바로 아래에, 교과전담 등 나머지는 맨 끝에 둔다.
    const extraTeachers = accounts.filter(a => a.tab === "teacher" && !teacherList.some(t => t.id === a.id));
    const teacherAccounts = [
        ...teacherList.flatMap(t => [t, ...extraTeachers.filter(a => a.id.startsWith(`${t.id} `)).map(a => ({ id: a.id, name: `${t.name.replace(/ \(.*\)$/, "")} ${a.id.slice(t.id.length + 1)} (${a.id})` }))]),
        ...extraTeachers.filter(a => !teacherList.some(t => a.id.startsWith(`${t.id} `))).map(a => ({ id: a.id, name: a.id })),
    ];

    useEffect(() => {
        // Initialize teacher account selector using non-sensitive static CLASS_LIST
        const teachers = CLASS_LIST.map(c => ({
            id: c.id || c.code,
            name: c.name ? `${c.name} (${c.id || c.code})` : (c.id || c.code)
        }));
        setTeacherList(teachers);
        if (teachers.length > 0) {
            setSelectedUserId(teachers[0].id);
        }
    }, []);

    const currentId = () => loginType === "teacher" ? selectedUserId : loginType === "staff" ? staffId : adminId;
    const changeExpired = async () => {
        if (newPw.length < 8) { setError("새 비밀번호는 8자 이상이어야 합니다."); return; }
        if (newPw !== newPw2) { setError("새 비밀번호 두 칸이 서로 다릅니다."); return; }
        setLoading(true);
        try {
            await axios.post(`${API_BASE_URL}/api/v1/auth/expired-password`, { user_id: currentId(), current_password: password, new_password: newPw }, { withCredentials: true });
            setExpired(false); setPassword(newPw); setNewPw(""); setNewPw2("");
            setError("새 비밀번호로 바꿨습니다. 로그인을 눌러 주세요.");
        } catch (err: any) {
            const d = err.response?.data?.detail;
            setError(typeof d === "string" ? d : "비밀번호를 바꾸지 못했습니다.");
        } finally { setLoading(false); }
    };

    const handleLogin = async (e?: React.FormEvent) => {
        if (e) e.preventDefault();
        if (expired) { await changeExpired(); return; }

        setLoading(true);
        setError("");

        try {
            let userId = "";

            if (loginType === "teacher") {
                userId = selectedUserId;
                if (!userId) {
                    setError("올바르지 않은 계정 선택입니다.");
                    setLoading(false);
                    return;
                }
            } else if (loginType === "staff") {
                userId = staffId;
            } else {
                userId = adminId;
            }

            const apiUrl = API_BASE_URL;
            const response = await axios.post(`${apiUrl}/api/v1/auth/login`, {
                user_id: userId,
                password: password
            }, {
                withCredentials: true
            });

            try { if (publicPc) sessionStorage.setItem("pbst_public_pc", "1"); else sessionStorage.removeItem("pbst_public_pc"); } catch { }
            const userData = response.data.user;
            login(userData);

            // 첫 화면: 학생정보 및 이해자료 작성 도우미(늘봄실장은 위기행동기록)
            router.push(userData?.role === "afterschool" ? '/behavior' : '/student-info');

        } catch (err: any) {
            const d = err.response?.data?.detail;
            if (d?.code === "PASSWORD_EXPIRED") { setExpired(true); setError(d.message); return; }
            setError(typeof d === "string" ? d : "로그인에 실패했습니다.");
        } finally {
            setLoading(false);
        }
    };

    return (
        <div style={{
            minHeight: '100vh',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            background: 'linear-gradient(135deg, #1e3a8a 0%, #3730a3 100%)',
            padding: '20px'
        }}>
            <div style={{
                background: 'white',
                borderRadius: '24px',
                boxShadow: '0 20px 60px rgba(0,0,0,0.3)',
                width: '100%',
                maxWidth: '1000px',
                display: 'flex',
                overflow: 'hidden',
                minHeight: '640px'
            }}>
                {/* Left Side: Hero Image (Hidden on mobile) */}
                <div style={{
                    flex: 1.2,
                    position: 'relative',
                    overflow: 'hidden',
                    display: 'flex',
                    flexDirection: 'column',
                }}>
                    <div style={{ width: '100%', height: '50px', background: 'white', flexShrink: 0 }} />
                    <img
                        src="/login-banner.png"
                        alt="바르고 건강하게 자립의 꿈을 실현하는 경은학교"
                        style={{ width: '100%', height: '130px', objectFit: 'cover', objectPosition: 'left center', display: 'block', flexShrink: 0 }}
                    />
                    <div style={{ position: 'relative', width: '100%', flex: 1, minHeight: 0, paddingTop: '20px', boxSizing: 'border-box', background: '#FFF5EA' }}>
                        <img
                            src="/hero-bg.png"
                            alt="특수교육 교구 자료"
                            style={{
                                width: '100%',
                                height: '100%',
                                objectFit: 'contain',
                                objectPosition: 'top'
                            }}
                        />
                        {/* Overlay to blend with brand */}
                        <div style={{
                            position: 'absolute',
                            top: 0, left: 0, right: 0, bottom: 0,
                            background: 'linear-gradient(to right, rgba(30,58,138,0.1) 0%, rgba(30,58,138,0) 50%, rgba(255,255,255,0.1) 100%)'
                        }} />

                        {/* User Requested Watermark */}
                        <div style={{
                            position: 'absolute',
                            bottom: '25px',
                            right: '25px',
                            color: 'rgba(255, 255, 255, 0.4)', // Very light color as requested
                            fontSize: '14px',
                            fontWeight: '600',
                            textShadow: '1px 1px 2px rgba(0,0,0,0.2)',
                            pointerEvents: 'none',
                            textAlign: 'right',
                            lineHeight: '1.4',
                            letterSpacing: '0.5px'
                        }}>
                            Jongho Park<br />
                            Special Educator · BCBA
                        </div>
                    </div>
                </div>

                {/* Right Side: Login Form */}
                <div style={{
                    width: '450px',
                    padding: '50px',
                    display: 'flex',
                    flexDirection: 'column',
                    justifyContent: 'center',
                    background: 'white'
                }}>
                    <div style={{ textAlign: 'center', marginBottom: '40px' }}>
                        <h1 style={{ margin: '0 0 10px', color: '#1e3a8a', fontSize: '2.2rem', fontWeight: 800, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                            <img src="/logo/school-logo.png" alt="경은학교 로고" style={{ height: '64px', marginRight: '15px', borderRadius: '50%', backgroundColor: 'white' }} />
                            경은PBST
                        </h1>
                        <p style={{ margin: 0, color: '#64748b', fontSize: '1rem', fontWeight: 500 }}>
                            통합관리플랫폼 로그인
                        </p>
                    </div>

                    {error && (
                        <div style={{
                            padding: '12px', marginBottom: '25px',
                            backgroundColor: '#fef2f2', color: '#dc2626',
                            border: '1px solid #fee2e2',
                            borderRadius: '10px', textAlign: 'center', fontSize: '0.9rem'
                        }}>
                            ⚠️ {error}
                        </div>
                    )}

                    {/* Tabs */}
                    <div style={{ display: 'flex', marginBottom: '30px', background: '#f8fafc', padding: '4px', borderRadius: '12px' }}>
                        <button
                            onClick={() => { setLoginType("teacher"); setPassword(""); setError(""); setExpired(false); }}
                            style={{
                                flex: 1, padding: '12px 4px', border: 'none',
                                background: loginType === "teacher" ? 'white' : 'transparent',
                                borderRadius: '8px',
                                boxShadow: loginType === "teacher" ? '0 4px 12px rgba(0,0,0,0.05)' : 'none',
                                color: loginType === "teacher" ? '#1e3a8a' : '#64748b',
                                fontWeight: '700', fontSize: '0.9rem', cursor: 'pointer', whiteSpace: 'nowrap',
                                transition: 'all 0.2s'
                            }}
                        >
                            👨‍🏫 담임
                        </button>
                        <button
                            type="button"
                            onClick={() => { setLoginType("staff"); setPassword(""); setError(""); setExpired(false); }}
                            style={{
                                flex: 1, padding: '12px 4px', border: 'none',
                                background: loginType === "staff" ? 'white' : 'transparent',
                                borderRadius: '8px',
                                boxShadow: loginType === "staff" ? '0 4px 12px rgba(0,0,0,0.05)' : 'none',
                                color: loginType === "staff" ? '#6d28d9' : '#64748b',
                                fontWeight: '700', fontSize: '0.9rem', cursor: 'pointer', whiteSpace: 'nowrap',
                                transition: 'all 0.2s'
                            }}
                        >
                            🏫 부장·늘봄
                        </button>
                        <button
                            onClick={() => { setLoginType("admin"); setPassword(""); setError(""); setExpired(false); }}
                            style={{
                                flex: 1, padding: '12px 4px', border: 'none',
                                background: loginType === "admin" ? 'white' : 'transparent',
                                borderRadius: '8px',
                                boxShadow: loginType === "admin" ? '0 4px 12px rgba(0,0,0,0.05)' : 'none',
                                color: loginType === "admin" ? '#ef4444' : '#64748b',
                                fontWeight: '700', fontSize: '0.9rem', cursor: 'pointer', whiteSpace: 'nowrap',
                                transition: 'all 0.2s'
                            }}
                        >
                            🛡️ 관리자
                        </button>
                    </div>

                    <form onSubmit={handleLogin} style={{ display: 'flex', flexDirection: 'column', gap: '24px' }}>
                        {loginType === "teacher" ? (
                            <div>
                                <label style={{ display: 'block', marginBottom: '10px', fontWeight: '700', color: '#334155', fontSize: '0.88rem' }}>
                                    계정 선택
                                </label>
                                <select
                                    value={selectedUserId}
                                    onChange={(e) => setSelectedUserId(e.target.value)}
                                    style={{
                                        width: '100%', padding: '14px', border: '1.5px solid #e2e8f0',
                                        borderRadius: '12px', fontSize: '1rem', backgroundColor: '#fff',
                                        outline: 'none', transition: 'border-color 0.2s'
                                    }}
                                >
                                    {teacherAccounts.map(t => (
                                        <option key={t.id} value={t.id}>{t.name}</option>
                                    ))}
                                </select>
                            </div>
                        ) : loginType === "staff" ? (
                            <div>
                                <label style={{ display: 'block', marginBottom: '10px', fontWeight: '700', color: '#334155', fontSize: '0.88rem' }}>
                                    계정 선택
                                </label>
                                <select
                                    value={staffId}
                                    onChange={(e) => setStaffId(e.target.value)}
                                    aria-label="과정부장·늘봄실장 계정"
                                    style={{
                                        width: '100%', padding: '14px', border: '1.5px solid #e2e8f0',
                                        borderRadius: '12px', fontSize: '1rem', backgroundColor: '#fff', outline: 'none'
                                    }}
                                >
                                    {staffAccounts.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
                                </select>
                            </div>
                        ) : adminAccounts.length > 0 ? (
                            <div>
                                <label style={{ display: 'block', marginBottom: '10px', fontWeight: '700', color: '#334155', fontSize: '0.88rem' }}>
                                    계정 선택
                                </label>
                                <select
                                    value={adminId}
                                    onChange={(e) => setAdminId(e.target.value)}
                                    aria-label="관리자·담당자 계정"
                                    style={{
                                        width: '100%', padding: '14px', border: '1.5px solid #e2e8f0',
                                        borderRadius: '12px', fontSize: '1rem', backgroundColor: '#fff', outline: 'none'
                                    }}
                                >
                                    {adminAccounts.map(t => <option key={t.id} value={t.id}>{t.id}</option>)}
                                </select>
                            </div>
                        ) : (
                            <div style={{
                                padding: '16px', backgroundColor: '#fef2f2', borderRadius: '12px',
                                border: '1px solid #fee2e2', color: '#b91c1c', fontSize: '0.88rem',
                                display: 'flex', alignItems: 'center', gap: '10px'
                            }}>
                                <span>🔒 <b>전체 관리자(admin)</b> 계정으로 로그인합니다.</span>
                            </div>
                        )}

                        <div>
                            <label style={{ display: 'block', marginBottom: '10px', fontWeight: '700', color: '#334155', fontSize: '0.88rem' }}>
                                비밀번호
                            </label>
                            <input
                                type="password"
                                value={password}
                                onChange={(e) => setPassword(e.target.value)}
                                placeholder="비밀번호를 입력하세요"
                                style={{
                                    width: '100%', padding: '14px', border: '1.5px solid #e2e8f0',
                                    borderRadius: '12px', fontSize: '1rem', outline: 'none',
                                    transition: 'border-color 0.2s'
                                }}
                                required
                            />
                        </div>

                        {zeroPii && (
                            <label style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: '0.88rem', color: '#334155' }}>
                                <input type="checkbox" checked={publicPc} onChange={e => setPublicPc(e.target.checked)} />
                                공용 PC 모드 (실명 매핑을 이 탭에만 두고 닫으면 지움)
                            </label>
                        )}

                        {expired && (
                            <div style={{ display: 'grid', gap: 10 }}>
                                <input type="password" value={newPw} onChange={e => setNewPw(e.target.value)} placeholder="새 비밀번호 (8자 이상)" autoComplete="new-password"
                                    style={{ width: '100%', padding: '14px', border: '1.5px solid #f59e0b', borderRadius: '12px', fontSize: '1rem' }} />
                                <input type="password" value={newPw2} onChange={e => setNewPw2(e.target.value)} placeholder="새 비밀번호 한 번 더" autoComplete="new-password"
                                    style={{ width: '100%', padding: '14px', border: '1.5px solid #f59e0b', borderRadius: '12px', fontSize: '1rem' }} />
                            </div>
                        )}

                        <button
                            type="submit"
                            disabled={loading || (loginType === "teacher" && teacherList.length === 0)}
                            style={{
                                width: '100%', padding: '16px', marginTop: '10px',
                                backgroundColor: loading ? '#9ca3af' : (loginType === "teacher" ? '#1e3a8a' : '#ef4444'),
                                color: 'white', border: 'none', borderRadius: '12px',
                                fontSize: '1.1rem', fontWeight: '800',
                                cursor: loading ? 'not-allowed' : 'pointer',
                                boxShadow: '0 8px 20px rgba(0,0,0,0.1)',
                                transition: 'transform 0.1s, background 0.2s'
                            }}
                        >
                            {loading ? "처리 중..." : expired ? "새 비밀번호로 바꾸기" : "로그인"}
                        </button>
                    </form>

                    <div style={{ textAlign: 'center', marginTop: '40px', borderTop: '1px solid #f1f5f9', paddingTop: '20px' }}>
                        <p style={{ fontSize: '0.82rem', color: '#94a338b', margin: 0 }}>
                            Designed by <b style={{ color: '#64748b' }}>경은PBST Team</b>
                        </p>
                        <a href="/privacy" style={{ fontSize: '0.78rem', color: '#94a3b8', textDecoration: 'underline', marginTop: '6px', display: 'inline-block' }}>
                            개인정보처리방침 (AI 분석 기능)
                        </a>
                        <div style={{ marginTop: '10px', fontSize: '0.74rem', color: '#166534', background: '#f0fdf4', border: '1px solid #bbf7d0', borderRadius: '8px', padding: '6px 10px', lineHeight: 1.5 }}>
                            🔒 개인정보 보호 조치 적용 중 (1:1 직책 권한 통제 · 접속기록 보관 · AI 비식별 처리) | 2027.02 로컬 암호화 완전 비식별 전환 예정
                        </div>
                    </div>
                </div>
            </div>

            <style jsx>{`
                @media (max-width: 900px) {
                    div[style*="flex: 1.2"] {
                        display: none !important;
                    }
                    div[style*="width: 450px"] {
                        width: 100% !important;
                        padding: 40px 30px !important;
                    }
                    div[style*="maxWidth: 1000px"] {
                        maxWidth: 450px !important;
                    }
                }
            `}</style>
        </div>
    );
}

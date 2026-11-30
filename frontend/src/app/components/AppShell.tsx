"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import axios from "axios";
import { useAuth } from "./AuthProvider";
import SheetStatusBanner from "./SheetStatusBanner";
import { loadInitialDateRange, persistDateRange } from "../utils";
import { API_BASE_URL } from "../lib/api";

interface AppShellProps {
    currentPage: string;
    title?: string;
    subtitle?: string;
    headerActions?: React.ReactNode;
    children: React.ReactNode;
    hideDateFilter?: boolean;
}

interface NavItem {
    href: string;
    label: string;
    key: string;
    icon: string;
    external?: boolean;
    ssoTarget?: "ges-cu" | "ges-iep";
}

interface NavGroup {
    groupTitle: string;
    items: NavItem[];
}

export const CONSENT_ACCOUNT = "행동중재전문교사";

export default function AppShell({
    currentPage,
    title,
    subtitle,
    headerActions,
    children,
    hideDateFilter = false
}: AppShellProps) {
    const { user, logout, isAdmin, isDivisionHead, isAfterschool } = useAuth();
    const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

    // Date state with localStorage persistence
    const [startDate, setStartDate] = useState("");
    const [endDate, setEndDate] = useState("");
    const [isInitialized, setIsInitialized] = useState(false);

    useEffect(() => {
        const { start, end } = loadInitialDateRange();
        setStartDate(start);
        setEndDate(end);
        setIsInitialized(true);
    }, []);

    useEffect(() => {
        if (isInitialized && startDate && endDate) {
            persistDateRange(startDate, endDate);
        }
    }, [startDate, endDate, isInitialized]);

    const handleSearch = () => {
        window.dispatchEvent(
            new CustomEvent("pbis-date-change", {
                detail: { startDate, endDate }
            })
        );
    };

    const admin = isAdmin();
    const division = isDivisionHead();
    const unit = admin ? "전체" : division ? "과정" : "학급";
    // 계정 종류별 표시: 관리자·과정부장·늘봄실장·담임
    const roleBadge = admin ? { mark: "관", color: "#f59e0b", text: "관리자" }
        : division ? { mark: "부", color: "#7c3aed", text: `${user?.scope || ""} 과정부장` }
        : isAfterschool() ? { mark: "늘", color: "#059669", text: "늘봄실장" }
        : { mark: "담", color: "#2563eb", text: user?.class_id || "담임교사" };
    const afterschoolNav: NavGroup[] = [
        {
            groupTitle: "늘봄 위기행동",
            items: [
                { href: "/behavior", label: "위기행동기록", key: "behavior", icon: "🚨" },
                { href: "/logs", label: "늘봄 기록 조회", key: "logs", icon: "🗂️" },
                { href: "/afterschool", label: "늘봄 참여 학생", key: "afterschool", icon: "🌙" },
                { href: "/protocol", label: "프로토콜 안내", key: "protocol", icon: "📜" },
                { href: "/settings", label: "내 설정", key: "settings", icon: "⚙️" }
            ]
        }
    ];
    const navGroups: NavGroup[] = isAfterschool() ? afterschoolNav : [
        {
            groupTitle: "학기말 문서 작성 도우미",
            items: [
                { href: "/student-info", label: "학생정보 및 이해자료 작성 도우미", key: "student-info", icon: "📇" },
                { href: "https://ges-cu.vercel.app/foundation", label: "교과 평가 작성 도우미", key: "ext-cu", icon: "📝", external: true, ssoTarget: "ges-cu" },
                { href: "https://ges-iep.vercel.app/", label: "11-2월/2학기 IEP 평가 작성 도우미", key: "ext-iep", icon: "📋", external: true, ssoTarget: "ges-iep" },
                { href: "/target-behavior?step=handover", label: "Tier2,3 인수인계 자료 작성 도우미", key: "semester-handover", icon: "📄" }
            ]
        },
        {
            groupTitle: "운영",
            items: [
                // 담임도 관리자와 같은 메뉴를 쓰고, 화면은 자기 학급 범위로 열린다
                { href: "/", label: `${unit}대시보드`, key: "dashboard", icon: "📊" },
                { href: "/briefing", label: admin ? "관리자 브리핑" : `${unit} 브리핑`, key: "briefing", icon: "🗞️" },
                { href: "/today", label: "오늘 할 일", key: "today", icon: "🧭" },
                { href: "/admin/approvals", label: "결재함", key: "approvals", icon: "✅" },
                // 동의서는 행동중재전문교사 계정에만 보인다(2026-11-27, 양식 검토 중)
                ...(user?.id === CONSENT_ACCOUNT ? [{ href: "/consent", label: "동의서", key: "consent", icon: "✍️" }] : [])
            ]
        },
        {
            groupTitle: "위기행동",
            items: [
                { href: "/protocol", label: "프로토콜 안내", key: "protocol", icon: "📜" },
                { href: "/behavior", label: "위기행동기록", key: "behavior", icon: "🚨" },
                { href: "/logs", label: "전체 로그", key: "logs", icon: "🗂️" },
                { href: "/crisis", label: "위기행동관리", key: "crisis", icon: "🚦" }
            ]
        },
        {
            groupTitle: "Tier1",
            items: [
                { href: "/tier1", label: "Tier1관리", key: "tier1", icon: "🌱" },
                { href: "/class-rules", label: "학급규칙/토큰", key: "class-rules", icon: "🪙" },
                { href: "/picture-word", label: "경은그림말", key: "picture-word", icon: "🎨" },
                { href: "/board", label: "자료 공유 게시판", key: "board", icon: "💬" }
            ]
        },
        {
            groupTitle: "Tier2",
            items: [
                { href: "/cico", label: "CICO관리", key: "cico", icon: "🗂️" },
                { href: "/cico-record", label: "CICO기록", key: "cico-record", icon: "📝" },
                { href: "/sst", label: "SST관리", key: "sst", icon: "🤝" }
            ]
        },
        {
            groupTitle: "Tier3",
            items: [
                { href: "/tier3", label: "Tier3관리", key: "tier3", icon: "🧩" },
                { href: "/tier3plus", label: "Tier3+관리", key: "tier3plus", icon: "🏥" },
                { href: "/target-behavior", label: "개별학생 행동중재", key: "target-behavior", icon: "🧩" },
                { href: "/ebp", label: "경기Be-Able EBP", key: "ebp", icon: "📚" }
            ]
        },
        {
            groupTitle: "협의회",
            items: [
                { href: "/meeting", label: admin ? "학교 협의회" : `${unit} 협의회`, key: "meeting", icon: "🤝" }
            ]
        },
        {
            groupTitle: "관리",
            items: [
                { href: "/tier-status", label: "Tier현황", key: "tier-status", icon: "📋" },
                { href: "/roster", label: admin ? "학생 명단" : division ? "과정 학생 명단" : "우리 반 명단", key: "roster", icon: "🏫" },
                admin
                    ? { href: "/admin", label: "관리자설정", key: "admin", icon: "⚙️" }
                    : { href: "/settings", label: "내 설정", key: "settings", icon: "⚙️" }
            ]
        }
    ];

    if (!user) return null;

    return (
        <div className="app-layout">
            {mobileMenuOpen && (
                <div className="mobile-sidebar-backdrop" onClick={() => setMobileMenuOpen(false)} />
            )}
            {/* Desktop Left Sidebar */}
            <aside className={`app-sidebar ${mobileMenuOpen ? "mobile-open" : ""}`}>
                <div style={{ padding: "18px 20px", borderBottom: "1px solid rgba(255, 255, 255, 0.08)", display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                    <Link href="/" style={{ display: "flex", alignItems: "center", gap: "10px", color: "white", fontWeight: 800, fontSize: "1.1rem", letterSpacing: "-0.02em" }}>
                        <img src="/logo/school-logo.png" alt="경은학교 로고" style={{ height: "32px", width: "32px", borderRadius: "50%", backgroundColor: "white", padding: "2px" }} />
                        <span className="sidebar-logo-text">경은PBST</span>
                    </Link>
                    <button
                        onClick={() => setMobileMenuOpen(false)}
                        className="mobile-close-btn"
                        style={{ display: "none", background: "none", border: "none", color: "white", fontSize: "1.2rem", cursor: "pointer" }}
                    >
                        ✕
                    </button>
                </div>

                <nav style={{ padding: "14px 10px", flex: 1, overflowY: "auto" }}>
                    {navGroups.map((group, gIdx) => (
                        <div key={gIdx} style={{ marginBottom: "16px" }}>
                            <div className="sidebar-group-label" style={{ padding: "0 10px 6px", fontSize: "0.72rem", fontWeight: 700, color: "#64748b", letterSpacing: "0.05em", textTransform: "uppercase" }}>
                                {group.groupTitle}
                            </div>
                            <div style={{ display: "flex", flexDirection: "column", gap: "2px" }}>
                                {group.items.map((item) => {
                                    const isActive = currentPage === item.key;
                                    const linkStyle: React.CSSProperties = {
                                        display: "flex",
                                        alignItems: "center",
                                        gap: "10px",
                                        padding: "8px 12px",
                                        borderRadius: "8px",
                                        fontSize: "0.85rem",
                                        fontWeight: isActive ? 700 : 500,
                                        color: isActive ? "#ffffff" : "#94a3b8",
                                        backgroundColor: isActive ? "var(--bg-sidebar-active)" : "transparent",
                                        borderLeft: isActive ? "3px solid #3b82f6" : "3px solid transparent",
                                        transition: "all 0.15s ease"
                                    };
                                    if (item.external) {
                                        const handleExternalClick = async (e: React.MouseEvent<HTMLAnchorElement>) => {
                                            setMobileMenuOpen(false);
                                            if (!item.ssoTarget) return;
                                            e.preventDefault();
                                            const popup = window.open("", "_blank");
                                            if (popup) popup.opener = null;
                                            let targetUrl = item.href;
                                            try {
                                                const res = await axios.post(
                                                    `${API_BASE_URL}/api/v1/auth/sso-token`,
                                                    { target: item.ssoTarget },
                                                    { withCredentials: true }
                                                );
                                                const token = res.data?.token;
                                                if (token) {
                                                    const base = item.href.split("#")[0];
                                                    targetUrl = `${base}#sso=${encodeURIComponent(token)}`;
                                                }
                                            } catch {
                                                // SSO 토큰 발급 실패 시 일반 링크로 폴백
                                            }
                                            if (popup) {
                                                popup.location.href = targetUrl;
                                            } else {
                                                window.location.href = targetUrl;
                                            }
                                        };
                                        return (
                                            <a
                                                key={item.key}
                                                href={item.href}
                                                target="_blank"
                                                rel="noopener noreferrer"
                                                className="sidebar-link"
                                                onClick={handleExternalClick}
                                                style={linkStyle}
                                            >
                                                <span style={{ fontSize: "1.05rem", width: "20px", textAlign: "center" }}>{item.icon}</span>
                                                <span className="sidebar-link-text">{item.label}</span>
                                            </a>
                                        );
                                    }
                                    // Reload this route so its initial step is read even from the same page.
                                    const MenuLink = item.key === "semester-handover" || item.key === "target-behavior" ? "a" : Link;
                                    return (
                                        <MenuLink
                                            key={item.key}
                                            href={item.href}
                                            className={`sidebar-link ${isActive ? "active" : ""}`}
                                            onClick={() => setMobileMenuOpen(false)}
                                            style={linkStyle}
                                        >
                                            <span style={{ fontSize: "1.05rem", width: "20px", textAlign: "center" }}>{item.icon}</span>
                                            <span className="sidebar-link-text">{item.label}</span>
                                        </MenuLink>
                                    );
                                })}
                            </div>
                        </div>
                    ))}
                </nav>

                {/* Privacy Policy Link */}
                <div style={{ padding: "0 16px 8px" }}>
                    <a href="/privacy" className="sidebar-link-text" style={{ fontSize: "0.7rem", color: "#64748b", textDecoration: "underline" }}>
                        개인정보처리방침 (AI 분석 기능)
                    </a>
                </div>

                {/* Sidebar Bottom User Info */}
                <div style={{ padding: "14px 16px", borderTop: "1px solid rgba(255, 255, 255, 0.08)", background: "rgba(0,0,0,0.2)" }}>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: "8px", overflow: "hidden" }}>
                            <div style={{ width: "28px", height: "28px", borderRadius: "50%", background: roleBadge.color, display: "flex", alignItems: "center", justifyContent: "center", fontSize: "0.8rem", color: "white", fontWeight: 700, flexShrink: 0 }}>
                                {roleBadge.mark}
                            </div>
                            <div className="sidebar-link-text" style={{ overflow: "hidden" }}>
                                <div style={{ fontSize: "0.8rem", fontWeight: 700, color: "white", whiteSpace: "nowrap", textOverflow: "ellipsis", overflow: "hidden" }}>
                                    {user.name || user.id}
                                </div>
                                <div style={{ fontSize: "0.7rem", color: "#94a3b8" }}>
                                    {roleBadge.text}
                                </div>
                            </div>
                        </div>
                        <button
                            onClick={logout}
                            style={{ background: "rgba(255,255,255,0.06)", border: "1px solid rgba(255,255,255,0.12)", color: "#e2e8f0", cursor: "pointer", fontSize: "0.72rem", fontWeight: 700, padding: "6px 10px", borderRadius: "6px", flexShrink: 0 }}
                        >
                            로그아웃
                        </button>
                    </div>
                </div>
            </aside>

            {/* Main Application Area */}
            <div className="app-main-wrapper">
                {/* Top Utility Bar */}
                <header className="app-topbar">
                    <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
                        <button
                            onClick={() => setMobileMenuOpen(true)}
                            className="mobile-hamburger"
                            style={{ display: "none", background: "none", border: "1px solid var(--border-subtle)", borderRadius: "6px", padding: "6px 10px", fontSize: "1rem", cursor: "pointer" }}
                        >
                            ☰
                        </button>
                        <div>
                            <div style={{ fontSize: "0.95rem", fontWeight: 800, color: "var(--text-primary)", display: "flex", alignItems: "center", gap: "6px" }}>
                                {title || "경은PBST 통합관리플랫폼"}
                            </div>
                            {subtitle && (
                                <div style={{ fontSize: "0.75rem", color: "var(--text-muted)", marginTop: "1px" }}>
                                    {subtitle}
                                </div>
                            )}
                        </div>
                    </div>

                    {/* Date Picker & Utility Right */}
                    <div style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap", rowGap: "8px" }}>
                        {!hideDateFilter && (
                            <div className="app-date-filter" style={{ display: "flex", alignItems: "center", gap: "6px", background: "var(--bg-subtle)", padding: "4px 8px", borderRadius: "8px", border: "1px solid var(--border-subtle)", flexShrink: 0, whiteSpace: "nowrap" }}>
                                <span style={{ fontSize: "0.75rem", fontWeight: 700, color: "var(--text-secondary)", whiteSpace: "nowrap" }}>📅 분석기간</span>
                                <input
                                    type="date"
                                    value={startDate}
                                    onChange={(e) => setStartDate(e.target.value)}
                                    style={{ border: "1px solid var(--border-subtle)", borderRadius: "6px", padding: "3px 6px", fontSize: "0.78rem", outline: "none", background: "white" }}
                                />
                                <span style={{ color: "var(--text-muted)", fontSize: "0.75rem" }}>~</span>
                                <input
                                    type="date"
                                    value={endDate}
                                    onChange={(e) => setEndDate(e.target.value)}
                                    style={{ border: "1px solid var(--border-subtle)", borderRadius: "6px", padding: "3px 6px", fontSize: "0.78rem", outline: "none", background: "white" }}
                                />
                                <button
                                    onClick={handleSearch}
                                    className="btn btn-primary"
                                    style={{ padding: "4px 10px", fontSize: "0.75rem" }}
                                >
                                    조회
                                </button>
                            </div>
                        )}

                        {headerActions && (
                            <div style={{ display: "flex", alignItems: "center", gap: "8px", flexShrink: 0 }}>
                                {headerActions}
                            </div>
                        )}

                        <div style={{ display: "flex", alignItems: "center", gap: "6px", paddingLeft: "8px", borderLeft: "1px solid var(--border-subtle)", flexShrink: 0, whiteSpace: "nowrap" }}>
                            <span className={`badge ${isAdmin() ? "badge-tier2" : "badge-neutral"}`} style={{ fontSize: "0.72rem" }}>
                                {admin ? "🛡️ 관리자" : `👨‍🏫 ${roleBadge.text}`}
                            </span>
                            <button
                                onClick={logout}
                                className="btn btn-secondary"
                                style={{ padding: "4px 8px", fontSize: "0.75rem" }}
                            >
                                로그아웃
                            </button>
                        </div>
                    </div>
                </header>

                {/* Page Main Content Area */}
                <main className="app-content">
                    <SheetStatusBanner />
                    {children}
                </main>
            </div>

            <style jsx>{`
                .sidebar-link:hover {
                    background-color: var(--bg-sidebar-hover) !important;
                    color: #ffffff !important;
                }
                @media (max-width: 1024px) {
                    .mobile-hamburger {
                        display: block !important;
                    }
                    .mobile-sidebar-backdrop {
                        position: fixed;
                        inset: 0;
                        background: rgba(0, 0, 0, 0.4);
                        z-index: 90;
                    }
                    .app-sidebar {
                        position: fixed;
                        top: 0;
                        left: -240px;
                        height: 100vh;
                        width: 220px;
                        transition: left 0.25s ease-in-out;
                        box-shadow: 2px 0 10px rgba(0,0,0,0.3);
                    }
                    .app-sidebar.mobile-open {
                        left: 0 !important;
                    }
                    .mobile-close-btn {
                        display: block !important;
                    }
                }
            `}</style>
        </div>
    );
}

"use client";

import { useEffect, useState } from "react";
import { API_BASE_URL } from "../../lib/api";

const evaluationOrigins = new Set(["https://ges-iep.vercel.app", "https://ges-cu.vercel.app"]);

export default function ExportStudentProfile() {
    const [status, setStatus] = useState("PBST 저장 자료를 확인하는 중입니다.");

    useEffect(() => {
        const origin = new URLSearchParams(window.location.hash.slice(1)).get("origin");
        const opener = window.opener;
        if (!origin || !evaluationOrigins.has(origin) || !opener) {
            setStatus("평가 도우미에서 자료 가져오기를 열어 주세요.");
            return;
        }
        const controller = new AbortController();
        let requested = false;
        async function receive(event: MessageEvent) {
            if (event.origin !== origin || event.source !== opener || requested ||
                event.data?.type !== "pbst-profile-request" ||
                typeof event.data.code !== "string" || !/^[0-9]{4}$/.test(event.data.code)) return;
            requested = true;
            try {
                const response = await fetch(`${API_BASE_URL}/api/v1/bip/student-profile-export`, {
                    method: "POST",
                    credentials: "include",
                    cache: "no-store",
                    signal: controller.signal,
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ student_code: event.data.code }),
                });
                if (response.status === 401) throw new Error("PBST에 로그인한 뒤 다시 가져오세요.");
                if (response.status === 403 || response.status === 404) throw new Error("이 학생의 저장 자료를 열 수 없습니다.");
                if (!response.ok) throw new Error("PBST 저장 자료를 불러오지 못했습니다.");
                const { text } = await response.json();
                opener.postMessage({ type: "pbst-profile-result", text }, origin);
            } catch (error) {
                if (controller.signal.aborted) return;
                opener.postMessage({
                    type: "pbst-profile-result",
                    error: error instanceof Error ? error.message : "PBST 저장 자료를 불러오지 못했습니다.",
                }, origin);
            }
        }
        window.addEventListener("message", receive);
        opener.postMessage({ type: "pbst-profile-ready" }, origin);
        return () => {
            controller.abort();
            window.removeEventListener("message", receive);
        };
    }, []);

    return <main style={{ padding: 24 }} role="status">{status}</main>;
}

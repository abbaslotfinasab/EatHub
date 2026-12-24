import { useEffect, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import {
    Alert,
    Box,
    Button,
    Card,
    CardContent,
    CircularProgress,
    Divider,
    Stack,
    Typography,
} from "@mui/material";
import { CheckCircleOutlined, LockOutlined } from "@mui/icons-material";

import { apiClient } from "../../data/http/http-client";
import { useAuthStore } from "../store/auth.store";

type ConfirmationSummary = {
    capability: string;
    version: string;
    operation: {
        title: string;
        order_id: number;
        target_status: string;
    };
    expires_at: string;
};

type ConfirmationResult = {
    status: "completed";
    capability: string;
    version: string;
    result: {
        id: number;
        status: string;
    };
};

type ViewState =
    | { kind: "loading" }
    | { kind: "pending"; summary: ConfirmationSummary }
    | { kind: "completed"; result: ConfirmationResult }
    | { kind: "expired" }
    | { kind: "unavailable"; message: string };

function isAxiosStatus(error: unknown, status: number): boolean {
    return Boolean(
        error &&
        typeof error === "object" &&
        "response" in error &&
        error.response &&
        typeof error.response === "object" &&
        "status" in error.response &&
        error.response.status === status
    );
}

export function ConfirmationApprovalPage() {
    const { locator = "" } = useParams();
    const location = useLocation();
    const navigate = useNavigate();
    const accessToken = useAuthStore((state) => state.accessToken);
    const [view, setView] = useState<ViewState>({ kind: "loading" });
    const [submitting, setSubmitting] = useState(false);

    // API_BASE_URL already points at the API root (for example, /api).
    const confirmationPath = `/capability-confirmations/${encodeURIComponent(locator)}/`;

    useEffect(() => {
        if (!accessToken) {
            navigate("/login", {
                replace: true,
                state: { from: `${location.pathname}${location.search}` },
            });
            return;
        }

        let active = true;
        const load = async () => {
            try {
                const response = await apiClient.get<ConfirmationSummary>(confirmationPath);
                if (active) setView({ kind: "pending", summary: response.data });
            } catch (error) {
                if (!active) return;
                if (isAxiosStatus(error, 410)) {
                    setView({ kind: "expired" });
                    return;
                }

                // A previous approval may have completed while the browser was closed.
                try {
                    const result = await apiClient.get<ConfirmationResult>(`${confirmationPath}result/`);
                    if (active) setView({ kind: "completed", result: result.data });
                } catch {
                    if (active) {
                        setView({
                            kind: "unavailable",
                            message: "این درخواست دیگر قابل تأیید نیست یا دسترسی لازم را ندارید.",
                        });
                    }
                }
            }
        };

        void load();
        return () => {
            active = false;
        };
    }, [accessToken, confirmationPath, location.pathname, location.search, navigate]);

    const handleApprove = async () => {
        if (view.kind !== "pending" || submitting) return;
        setSubmitting(true);
        try {
            const response = await apiClient.post<ConfirmationResult>(confirmationPath, {});
            setView({ kind: "completed", result: response.data });
        } catch (error) {
            if (isAxiosStatus(error, 410)) {
                setView({ kind: "expired" });
                return;
            }
            if (isAxiosStatus(error, 403)) {
                setView({
                    kind: "unavailable",
                    message: "حساب شما مجوز انجام این عملیات را ندارد.",
                });
                return;
            }

            // If the POST response was lost after commit, read back the committed result.
            try {
                const response = await apiClient.get<ConfirmationResult>(`${confirmationPath}result/`);
                setView({ kind: "completed", result: response.data });
            } catch {
                setView({
                    kind: "unavailable",
                    message: "تأیید انجام نشد یا نتیجه هنوز در دسترس نیست. برای جلوگیری از اجرای تکراری، ابتدا وضعیت درخواست را دوباره بررسی کنید.",
                });
            }
        } finally {
            setSubmitting(false);
        }
    };

    return (
        <Box
            sx={{
                minHeight: "100vh",
                display: "grid",
                placeItems: "center",
                bgcolor: "background.default",
                p: 2,
            }}
        >
            <Card sx={{ width: "100%", maxWidth: 560, borderRadius: 3 }}>
                <CardContent sx={{ p: { xs: 3, sm: 4 } }}>
                    <Stack spacing={3}>
                        <Stack direction="row" spacing={1.5} sx={{ alignItems: "center" }}>
                            <LockOutlined color="primary" />
                            <Typography variant="overline" color="text.secondary">
                                تأیید امن EatHub
                            </Typography>
                        </Stack>

                        {view.kind === "loading" && (
                            <Stack sx={{ alignItems: "center" }} spacing={2} py={5}>
                                <CircularProgress />
                                <Typography color="text.secondary">در حال بررسی درخواست…</Typography>
                            </Stack>
                        )}

                        {view.kind === "pending" && (
                            <>
                                <Box>
                                    <Typography variant="h5" sx={{ fontWeight: 800 }} gutterBottom>
                                        تأیید عملیات
                                    </Typography>
                                    <Typography color="text.secondary">
                                        قبل از ادامه، جزئیات عملیات را بررسی کنید. این تأیید فقط برای همین درخواست است.
                                    </Typography>
                                </Box>
                                <Divider />
                                <Stack spacing={1}>
                                    <Typography variant="caption" color="text.secondary">شرح عملیات</Typography>
                                    <Typography sx={{ fontWeight: 700 }}>
                                        {view.summary.operation.title}
                                    </Typography>
                                    <Typography variant="body2">
                                        سفارش شماره {view.summary.operation.order_id}
                                    </Typography>
                                    <Typography variant="body2">
                                        وضعیت جدید: {view.summary.operation.target_status}
                                    </Typography>
                                    <Typography variant="caption" color="text.secondary" sx={{ pt: 1 }}>
                                        اعتبار درخواست تا
                                    </Typography>
                                    <Typography>
                                        {new Date(view.summary.expires_at).toLocaleString("fa-IR")}
                                    </Typography>
                                </Stack>
                                <Alert severity="warning">
                                    با انتخاب «تأیید و اجرا»، عملیات ثبت‌شده توسط EatHub اجرا می‌شود. اطلاعات عملیات از مرورگر دریافت نمی‌شود.
                                </Alert>
                                <Button
                                    variant="contained"
                                    size="large"
                                    onClick={handleApprove}
                                    disabled={submitting}
                                    startIcon={submitting ? <CircularProgress size={18} color="inherit" /> : <LockOutlined />}
                                >
                                    {submitting ? "در حال تأیید…" : "تأیید و اجرا"}
                                </Button>
                            </>
                        )}

                        {view.kind === "completed" && (
                            <>
                                <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                                    <CheckCircleOutlined color="success" fontSize="large" />
                                    <Typography variant="h5" sx={{ fontWeight: 800 }}>عملیات با موفقیت انجام شد</Typography>
                                </Stack>
                                <Alert severity="success">نتیجه از ثبت قطعی سمت سرور بازیابی شده است.</Alert>
                                <Divider />
                                <Stack spacing={1}>
                                    <Typography variant="caption" color="text.secondary">شناسه سفارش</Typography>
                                    <Typography sx={{ fontWeight: 700 }}>{view.result.result.id}</Typography>
                                    <Typography variant="caption" color="text.secondary">وضعیت نهایی</Typography>
                                    <Typography sx={{ fontWeight: 700 }}>{view.result.result.status}</Typography>
                                </Stack>
                            </>
                        )}

                        {view.kind === "expired" && (
                            <Alert severity="warning">
                                مهلت این درخواست به پایان رسیده است. برای امنیت بیشتر، تأیید منقضی‌شده قابل تمدید نیست.
                            </Alert>
                        )}

                        {view.kind === "unavailable" && (
                            <Alert severity="error">{view.message}</Alert>
                        )}
                    </Stack>
                </CardContent>
            </Card>
        </Box>
    );
}

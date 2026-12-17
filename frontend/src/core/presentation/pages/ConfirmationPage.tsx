import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import {
    Alert,
    Box,
    Button,
    Card,
    CardContent,
    CircularProgress,
    Stack,
    Typography,
} from "@mui/material";
import { apiClient } from "../../data/http/http-client";

type ConfirmationStatus = "pending" | "approved" | "completed";

type ConfirmationDetails = {
    status: ConfirmationStatus;
    capability: string;
    version: string;
    operation: Record<string, unknown>;
    expires_at?: string;
    result?: ConfirmationExecutionResult | null;
};

type ConfirmationExecutionResult = {
    id: number;
    status: string;
};

type ConfirmationPostResponse = {
    status: "completed";
    capability: string;
    version: string;
    result: ConfirmationExecutionResult;
};

const getErrorMessage = (error: unknown, fallback: string) => {
    if (typeof error === "object" && error !== null && "response" in error) {
        const response = (error as { response?: { data?: { detail?: string } } }).response;
        return response?.data?.detail ?? fallback;
    }
    return fallback;
};

const isExecutionResult = (value: unknown): value is ConfirmationExecutionResult => {
    if (typeof value !== "object" || value === null) return false;
    const candidate = value as Record<string, unknown>;
    return (
        Number.isSafeInteger(candidate.id) &&
        typeof candidate.status === "string" &&
        candidate.status.length > 0
    );
};

const formatValue = (value: unknown) => {
    if (typeof value === "string") return value;
    if (value === null || value === undefined) return "—";
    if (typeof value === "number" || typeof value === "boolean") return String(value);
    return JSON.stringify(value);
};

export const ConfirmationPage = () => {
    const { locator } = useParams<{ locator: string }>();
    const [details, setDetails] = useState<ConfirmationDetails | null>(null);
    const [loading, setLoading] = useState(true);
    const [approving, setApproving] = useState(false);
    const [error, setError] = useState("");
    const [completed, setCompleted] = useState(false);
    const [executionResult, setExecutionResult] = useState<ConfirmationExecutionResult | null>(null);

    useEffect(() => {
        let active = true;

        const load = async () => {
            if (!locator) {
                setError("لینک تأیید معتبر نیست.");
                setLoading(false);
                return;
            }

            try {
                const { data } = await apiClient.get<ConfirmationDetails>(
                    `/capability-confirmations/${encodeURIComponent(locator)}/`,
                );
                if (active) {
                    setDetails(data);
                    if (data.status === "completed") {
                        setCompleted(true);
                        if (isExecutionResult(data.result)) {
                            setExecutionResult(data.result);
                        }
                    }
                }
            } catch (requestError) {
                if (active) {
                    setError(getErrorMessage(
                        requestError,
                        "دریافت جزئیات درخواست تأیید انجام نشد.",
                    ));
                }
            } finally {
                if (active) setLoading(false);
            }
        };

        void load();
        return () => {
            active = false;
        };
    }, [locator]);

    const approve = async () => {
        if (!locator || approving || completed) return;
        setApproving(true);
        setError("");
        try {
            const { data } = await apiClient.post<ConfirmationPostResponse>(
                `/capability-confirmations/${encodeURIComponent(locator)}/`,
                {},
            );
            if (data.status !== "completed" || !isExecutionResult(data.result)) {
                throw new Error("The confirmation API returned an invalid execution result.");
            }
            setExecutionResult(data.result);
            setCompleted(true);
        } catch (requestError) {
            setError(getErrorMessage(
                requestError,
                "اجرای عملیات تأییدشده انجام نشد. می‌توانی دوباره تلاش کنی؛ درخواست تکراری باید نتیجه ثبت‌شده را برگرداند.",
            ));
        } finally {
            setApproving(false);
        }
    };

    return (
        <Box sx={{ minHeight: "100vh", display: "grid", placeItems: "center", p: 2, bgcolor: "#F8FAFC", direction: "rtl" }}>
            <Card elevation={0} sx={{ width: "100%", maxWidth: 560, border: "1px solid #E5E7EB", borderRadius: 3 }}>
                <CardContent sx={{ p: { xs: 2.5, sm: 4 } }}>
                    <Stack spacing={2.5}>
                        <Box>
                            <Typography variant="h5" sx={{ fontWeight: 800 }}>
                                تأیید عملیات در EatHub
                            </Typography>
                            <Typography color="text.secondary" sx={{ mt: 1 }}>
                                قبل از تأیید، جزئیات عملیاتی را که درخواست شده با دقت بررسی کنید.
                            </Typography>
                        </Box>

                        {loading && (
                            <Box sx={{ display: "flex", justifyContent: "center", py: 4 }}>
                                <CircularProgress />
                            </Box>
                        )}

                        {error && <Alert severity="error">{error}</Alert>}

                        {completed && (
                            <Alert severity="success">
                                {executionResult
                                    ? "عملیات با موفقیت اجرا شد."
                                    : "این عملیات قبلاً اجرا شده است. برای جلوگیری از اجرای دوباره، تأیید مجدد غیرفعال شده است."}
                            </Alert>
                        )}

                        {executionResult && (
                            <Box sx={{ p: 2, bgcolor: "#F0FDF4", borderRadius: 2, border: "1px solid #BBF7D0" }}>
                                <Typography variant="subtitle2" sx={{ fontWeight: 800, mb: 1 }}>
                                    نتیجه اجرای عملیات
                                </Typography>
                                <Stack spacing={1}>
                                    <Box>
                                        <Typography variant="caption" color="text.secondary">شماره سفارش</Typography>
                                        <Typography sx={{ fontWeight: 700 }}>{executionResult.id}</Typography>
                                    </Box>
                                    <Box>
                                        <Typography variant="caption" color="text.secondary">وضعیت نهایی</Typography>
                                        <Typography sx={{ fontWeight: 700 }}>{executionResult.status}</Typography>
                                    </Box>
                                </Stack>
                            </Box>
                        )}

                        {details && (
                            <>
                                {!completed && (
                                    <Alert severity="warning">
                                        تأیید این درخواست به معنی اجازه اجرای همین عملیات مشخص است؛ جزئیات را با دقت بررسی کنید.
                                    </Alert>
                                )}
                                <Box sx={{ p: 2, bgcolor: "#F8FAFC", borderRadius: 2, border: "1px solid #E5E7EB" }}>
                                    <Typography variant="caption" color="text.secondary">قابلیت</Typography>
                                    <Typography sx={{ fontWeight: 700, overflowWrap: "anywhere" }}>{details.capability} · {details.version}</Typography>
                                    <Stack spacing={1.25} sx={{ mt: 2 }}>
                                        {Object.entries(details.operation ?? {}).map(([key, value]) => (
                                            <Box key={key}>
                                                <Typography variant="caption" color="text.secondary">{key}</Typography>
                                                <Typography sx={{ fontWeight: 600, overflowWrap: "anywhere" }}>{formatValue(value)}</Typography>
                                            </Box>
                                        ))}
                                    </Stack>
                                    {details.expires_at && (
                                        <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 2 }}>
                                            انقضا: {new Date(details.expires_at).toLocaleString()}
                                        </Typography>
                                    )}
                                </Box>
                                {!completed && (
                                    <Button variant="contained" size="large" onClick={approve} disabled={approving || loading}>
                                        {approving ? <CircularProgress size={22} color="inherit" /> : "تأیید و اجرای عملیات"}
                                    </Button>
                                )}
                            </>
                        )}
                    </Stack>
                </CardContent>
            </Card>
        </Box>
    );
};

import { Box } from "@mui/material";
import { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { IdentifierField } from "./IdentifierField";
import { PasswordField } from "./PasswordField";
import { ForgotPasswordLink } from "./ForgotPasswordLink";
import { LoginButton } from "./LoginButton";
import { RegisterLink } from "./RegisterLink";
import { useLogin } from "../../hooks/useLogin";

type ReturnLocation = {
    pathname?: unknown;
    search?: unknown;
    hash?: unknown;
};

const getSafeReturnPath = (value: unknown): string => {
    if (!value || typeof value !== "object") return "/dashboard";

    const candidate = value as ReturnLocation;
    const pathname = candidate.pathname;
    const search = candidate.search;
    const hash = candidate.hash;

    if (
        typeof pathname !== "string" ||
        !pathname.startsWith("/") ||
        pathname.startsWith("//") ||
        pathname === "/login" ||
        pathname === "/register" ||
        (search !== undefined && typeof search !== "string") ||
        (hash !== undefined && typeof hash !== "string")
    ) {
        return "/dashboard";
    }

    return `${pathname}${search ?? ""}${hash ?? ""}`;
};

export const LoginForm = () => {
    const login = useLogin();
    const navigate = useNavigate();
    const location = useLocation();

    const [identifier, setIdentifier] = useState("");
    const [password, setPassword] = useState("");

    const handleSubmit = async (event: React.FormEvent) => {
        event.preventDefault();

        try {
            await login(identifier, password);
            const state = location.state as { from?: unknown } | null;
            navigate(getSafeReturnPath(state?.from), { replace: true });
        } catch (error) {
            console.error("LOGIN FAILED:", error);
        }
    };

    return (
        <Box
            component="form"
            onSubmit={handleSubmit}
            sx={{ display: "flex", flexDirection: "column", gap: 3 }}
        >
            <IdentifierField value={identifier} onChange={setIdentifier} />
            <PasswordField value={password} onChange={setPassword} />
            <ForgotPasswordLink />
            <LoginButton />
            <RegisterLink />
        </Box>
    );
};
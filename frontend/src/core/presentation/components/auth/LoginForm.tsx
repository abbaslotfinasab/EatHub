import { Box } from "@mui/material";
import { useState } from "react";

import { IdentifierField } from "./IdentifierField.tsx";
import { PasswordField } from "./PasswordField";
import { ForgotPasswordLink } from "./ForgotPasswordLink";
import { LoginButton } from "./LoginButton";
import { RegisterLink } from "./RegisterLink";

import { useLogin } from "../../hooks/useLogin";

import { useLocation, useNavigate } from "react-router-dom";

export const LoginForm = () => {
    const login = useLogin();
    const navigate = useNavigate();
    const location = useLocation();

    const [identifier, setidentifier] = useState("");
    const [password, setPassword] = useState("");

    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault();

        try {
            await login(identifier, password);

            const requestedPath = (location.state as { from?: unknown } | null)?.from;
            const returnPath =
                typeof requestedPath === "string" &&
                requestedPath.startsWith("/") &&
                !requestedPath.startsWith("//")
                    ? requestedPath
                    : "/dashboard";

            navigate(returnPath, { replace: true });
        } catch (err) {
            console.error(err);
        }
    };

    return (
        <Box
            component="form"
            onSubmit={handleSubmit}
            sx={{
                display: "flex",
                flexDirection: "column",
                gap: 3,
            }}
        >
            <IdentifierField value={identifier} onChange={setidentifier} />

            <PasswordField value={password} onChange={setPassword} />

            <ForgotPasswordLink />

            <LoginButton />

            <RegisterLink />
        </Box>
    );
};

import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuthStore } from "../store/auth.store";
import { FullPageLoader } from "../pages/FullPageLoader";

export const AuthGuard = () => {
    const me = useAuthStore((s) => s.me);
    const isHydrating = useAuthStore((s) => s.isHydrating);
    const location = useLocation();

    if (isHydrating) return <FullPageLoader />;

    if (!me) {
        return (
            <Navigate
                to="/login"
                replace
                state={{ from: {
                    pathname: location.pathname,
                    search: location.search,
                    hash: location.hash,
                } }}
            />
        );
    }

    return <Outlet />;
};
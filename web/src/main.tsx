import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { isApiError, isAuthLoss, isMfaResetInProgress } from "./api/client";
import { keys } from "./api/hooks";
import { App } from "./App";
import "@fontsource-variable/inter/wght.css";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/components.css";
import "./styles/shell.css";
import "./styles/profiles.css";
import "./styles/pages.css";

// A 401 (session gone) or MFA-required answer anywhere sends the user back
// through the auth gate by re-reading /auth/me. While ResetMfaModal is awaiting
// confirmation of the new TOTP seed, suppress invalidation on mfa_enrollment_required
// so background polling does not unmount the QR modal mid-scan.
const onError = (e: unknown) => {
  if (isMfaResetInProgress() && isApiError(e) && e.code === "mfa_enrollment_required") return;
  if (isAuthLoss(e)) void queryClient.invalidateQueries({ queryKey: keys.me });
};

const queryClient = new QueryClient({
  queryCache: new QueryCache({ onError }),
  mutationCache: new MutationCache({ onError }),
  defaultOptions: {
    queries: {
      retry: (count, e) => {
        if (isApiError(e) && e.status >= 400 && e.status < 500) return false;
        return count < 2;
      },
      retryDelay: (n) => Math.min(8000, 2000 * 2 ** n),
      refetchOnWindowFocus: false,
      // Never sit silently "paused" (offline / unfocused tab): try, then show
      // the error state with its retry button.
      networkMode: "always",
    },
    mutations: { retry: false, networkMode: "always" },
  },
});

const root = document.getElementById("root");
if (!root) throw new Error("#root missing");

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);

import { createContext, useContext } from "react";
import type { Me } from "../../api/types";

export const MeContext = createContext<Me | null>(null);

export function useCurrentUser(): Me {
  const me = useContext(MeContext);
  if (!me) throw new Error("useCurrentUser outside the auth gate");
  return me;
}

export function useIsAdmin(): boolean {
  return useCurrentUser().operator.role === "admin";
}

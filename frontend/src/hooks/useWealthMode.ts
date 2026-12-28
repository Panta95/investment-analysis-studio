import { useAuth } from "../auth/AuthContext";
import { usePersistentPreference } from "./usePersistentPreference";

const parse = (raw: string | null) => raw === "wealth";
const serialize = (include: boolean) => include ? "wealth" : "investments";

/** Una preferenza di visualizzazione per utente, condivisa dalle panoramiche. */
export function useWealthMode() {
  const { user } = useAuth();
  const [includeAccounts, setIncludeAccounts] = usePersistentPreference(
    `wealth-mode:${user?.id ?? "anonymous"}`, parse, serialize
  );
  return { includeAccounts, setIncludeAccounts };
}

const parseCrypto = (raw: string | null) => raw !== "without";
const serializeCrypto = (include: boolean) => include ? "with" : "without";

/** Le cripto nel Patrimonio, per chi le ha: accese finché non le spegne. */
export function useWealthCrypto() {
  const { user, cryptoEnabled } = useAuth();
  const [includeCrypto, setIncludeCrypto] = usePersistentPreference(
    `wealth-crypto:${user?.id ?? "anonymous"}`, parseCrypto, serializeCrypto
  );
  return { cryptoEnabled, includeCrypto, setIncludeCrypto };
}

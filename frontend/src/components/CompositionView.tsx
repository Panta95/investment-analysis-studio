import { useAuth } from "../auth/AuthContext";
import { usePersistentPreference } from "../hooks/usePersistentPreference";
import SegmentedControl from "./SegmentedControl";

type CompositionView = "bars" | "donuts";

const parse = (raw: string | null): CompositionView => raw === "donuts" ? "donuts" : "bars";

/**
 * Barre o ciambelle: una preferenza di chi guarda. `scope` separa i modelli dai
 * portafogli reali, cosi' ciascuno ricorda la sua; dentro lo stesso tipo e' una sola.
 */
export function useCompositionView(scope: "model-composition" | "portfolio-composition") {
  const { user } = useAuth();
  return usePersistentPreference(`view:${user?.id ?? "anonymous"}:${scope}`, parse);
}

export function CompositionViewControl({ value, onChange }: { value: CompositionView; onChange: (value: CompositionView) => void }) {
  return <SegmentedControl ariaLabel="Vista composizione" value={value} onChange={v => onChange(v as CompositionView)}
    options={[{ value: "bars", label: "Barre" }, { value: "donuts", label: "Grafici" }]} />;
}

import type { DragEvent } from "react";

export function modelDragProps(id: string, group: string, enabled: boolean, onDrop: (id: string) => void) {
  return {
    onDragOver: (event: DragEvent) => { if (enabled && event.dataTransfer.types.includes("application/x-model-order")) event.preventDefault(); },
    onDrop: (event: DragEvent) => {
      if (!enabled) return;
      event.preventDefault();
      try {
        const data = JSON.parse(event.dataTransfer.getData("application/x-model-order"));
        if (data.group === group && typeof data.id === "string" && data.id !== id) onDrop(data.id);
      } catch { /* Ignore unrelated drops. */ }
    }
  };
}
export default function ModelOrderControls({ id, group, label, index, count, disabled, onMove }: {
  id: string; group: string; label: string; index: number; count: number; disabled: boolean; onMove: (direction: number) => void;
}) {
  return <span className="model-order-controls">
    <span className="model-drag-handle" draggable={!disabled} title={disabled ? "Scegli Manuale per riordinare" : `Trascina ${label}`} aria-hidden="true"
      onDragStart={e => { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("application/x-model-order", JSON.stringify({ id, group })); }}>⠿</span>
    <button type="button" className="secondary-button compact-action" disabled={disabled || index === 0} aria-label={`Sposta su ${label}`} onClick={() => onMove(-1)}>↑</button>
    <button type="button" className="secondary-button compact-action" disabled={disabled || index === count - 1} aria-label={`Sposta giù ${label}`} onClick={() => onMove(1)}>↓</button>
  </span>;
}

"use client";
import { KitPreview } from "./Companion";
import { useState } from "react";
import { workspaceId } from "@/lib/workspace-key";
import "./companion-switch.css";

const key = "kaarya:sarvam:" + workspaceId;
// Both workspaces are mounted after client hydration. Storage is optional.
export function useSessionVoice(ready: boolean) {
  // "on" or "off" once the worker has chosen, otherwise null.
  const [choice, change] = useState(() => {
    try {
      return workspaceId === "guest" ? null : sessionStorage.getItem(key);
    } catch {
      return null;
    }
  });
  function toggle(next: boolean) {
    change(next ? "on" : "off");
    if (workspaceId === "guest") return;
    try {
      sessionStorage.setItem(key, next ? "on" : "off");
    } catch {
      /* Keep the in-memory choice. */
    }
  }
  return [ready && choice === "on", toggle, ready && !choice] as const;
}

export function CompanionSwitch({
  profession,
  active,
  disabled,
  onChange,
}: {
  profession?: string;
  active: string;
  disabled: boolean;
  onChange: (name: "Mira" | "Arin") => void;
}) {
  return (
    <nav className="companionSwitch" aria-label="Choose companion">
      {(["Mira", "Arin"] as const).map((name) => (
        <button
          type="button"
          key={name}
          disabled={disabled}
          aria-pressed={active === name}
          onClick={() => {
            if (active !== name) onChange(name);
          }}
        >
          <KitPreview name={name} profession={profession} />
          {name}
        </button>
      ))}
    </nav>
  );
}

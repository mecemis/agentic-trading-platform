/**
 * Emergency Kill Switch — lightweight standalone page.
 *
 * Architecture requirement: works when React dashboard is down.
 * This is a minimal page with direct API calls, no shared state.
 */
import { useTranslation } from "react-i18next";

export function EmergencyPage() {
  const { t } = useTranslation("ops");

  const handleKillSwitch = async () => {
    if (!window.confirm(t("emergency.confirmKill"))) return;

    try {
      const res = await fetch("/api/v1/emergency/kill-switch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "Manual emergency kill via dashboard" }),
      });
      if (res.ok) {
        alert(t("emergency.killActivated"));
      } else {
        alert(t("emergency.failed", { status: `${res.status} ${res.statusText}` }));
      }
    } catch (err) {
      alert(t("emergency.networkError", { error: String(err) }));
    }
  };

  const handleForceCloseAll = async () => {
    if (!window.confirm(t("emergency.confirmForceClose"))) return;

    try {
      const res = await fetch("/api/v1/emergency/force-close-all", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "Manual force close via dashboard" }),
      });
      if (res.ok) {
        alert(t("emergency.forceCloseInitiated"));
      } else {
        alert(t("emergency.failed", { status: `${res.status} ${res.statusText}` }));
      }
    } catch (err) {
      alert(t("emergency.networkError", { error: String(err) }));
    }
  };

  return (
    <div style={{ maxWidth: 600, margin: "60px auto", fontFamily: "monospace" }}>
      <h1 style={{ color: "#dc2626" }}>{t("emergency.title")}</h1>
      <p>{t("emergency.subtitle")}</p>

      <div style={{ marginTop: 40 }}>
        <button
          onClick={handleKillSwitch}
          style={{
            width: "100%",
            padding: "20px",
            fontSize: "18px",
            backgroundColor: "#dc2626",
            color: "white",
            border: "none",
            cursor: "pointer",
            marginBottom: 20,
          }}
        >
          {t("emergency.killSwitchButton")}
        </button>

        <button
          onClick={handleForceCloseAll}
          style={{
            width: "100%",
            padding: "20px",
            fontSize: "18px",
            backgroundColor: "#ea580c",
            color: "white",
            border: "none",
            cursor: "pointer",
          }}
        >
          {t("emergency.forceCloseButton")}
        </button>
      </div>
    </div>
  );
}

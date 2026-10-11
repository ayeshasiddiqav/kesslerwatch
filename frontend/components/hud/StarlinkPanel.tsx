"use client";

import {
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  Info,
  Loader2,
  Lock,
  RefreshCw,
  Satellite,
  Shield,
  ShieldAlert,
  Terminal,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  fetchStarlinkCdm,
  fetchStarlinkSamples,
  fetchStarlinkStatus,
  parseStarlinkCdm,
  testStarlinkConnection,
  objectType,
  type CatalogEntry,
  type Conjunction,
  type StarlinkCdmResponse,
  type StarlinkConnectionTest,
  type StarlinkSample,
  type StarlinkStatus,
} from "@/lib/api";
import { PALETTE } from "@/lib/theme";
import { DecisionBadge } from "./DecisionCard";
import { EdgePanel } from "./EdgePanel";
import { DASH, Row, SectionTitle, TypeBadge } from "./Glass";
import { fmtPc } from "./RightPanel";

const DEFAULT_STARLINK_URL = "https://space-safety.starlink.com/api/v1";

type PanelTab = "overview" | "telemetry" | "raw" | "mtls";

function fmtCountdown(tcaIso: string, now: Date | null): string {
  if (!now || !tcaIso) return DASH;
  const ms = Date.parse(tcaIso) - now.getTime();
  const abs = Math.abs(ms);
  const h = Math.floor(abs / 3.6e6);
  const m = Math.floor((abs % 3.6e6) / 6e4);
  const s = Math.floor((abs % 6e4) / 1000);
  const body = h > 0 ? `${h} h ${String(m).padStart(2, "0")} m` : `${m} m ${String(s).padStart(2, "0")} s`;
  return ms >= 0 ? `in ${body}` : `${body} ago`;
}

export function StarlinkPanel({
  open,
  onToggle,
  top,
  panelTop,
  now,
  byNorad,
  onFocusConjunction,
  onInspectObject,
}: {
  open: boolean;
  onToggle: () => void;
  top: number;
  panelTop?: number;
  now: Date | null;
  byNorad: Map<number, CatalogEntry>;
  onFocusConjunction?: (c: Conjunction) => void;
  onInspectObject?: (norad: number) => void;
}) {
  const [tab, setTab] = useState<PanelTab>("overview");
  const [status, setStatus] = useState<StarlinkStatus | null>(null);
  const [samples, setSamples] = useState<StarlinkSample[]>([]);
  const [selectedId, setSelectedId] = useState<string>("starlink-4892-cosmos-deb");
  const [inputCdmId, setInputCdmId] = useState<string>("");
  const [cdmData, setCdmData] = useState<StarlinkCdmResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Manual raw paste modal/drawer state
  const [showPaste, setShowPaste] = useState(false);
  const [pastedText, setPastedText] = useState("");
  const [pasteLoading, setPasteLoading] = useState(false);

  // Connection test state
  const [testResult, setTestResult] = useState<StarlinkConnectionTest | null>(null);
  const [testingConn, setTestingConn] = useState(false);

  // Copy feedback state
  const [copiedCurl, setCopiedCurl] = useState(false);
  const [copiedKvn, setCopiedKvn] = useState(false);

  // Load status and samples on mount
  useEffect(() => {
    let active = true;
    Promise.all([fetchStarlinkStatus(), fetchStarlinkSamples()])
      .then(([st, sm]) => {
        if (!active) return;
        setStatus(st);
        setSamples(sm);
      })
      .catch((err) => {
        if (!active) return;
        console.error("Failed to load Starlink status:", err);
      });
    return () => {
      active = false;
    };
  }, []);

  // Load default CDM when opened or selectedId changes
  const loadCdm = useCallback(
    async (id: string, force = false) => {
      if (!id.trim()) return;
      setLoading(true);
      setError(null);
      try {
        const res = await fetchStarlinkCdm(id.trim(), "text/plain", force);
        setCdmData(res);
        setSelectedId(id.trim());
      } catch (e) {
        const msg = e instanceof ApiError ? e.message : (e as Error).message || "Failed to load Starlink CDM";
        setError(msg);
      } finally {
        setLoading(false);
      }
    },
    [],
  );

  // Initial fetch of default sample
  useEffect(() => {
    if (open && !cdmData && !loading) {
      void loadCdm(selectedId);
    }
  }, [open, cdmData, loading, selectedId, loadCdm]);

  // Handle manual raw CDM paste
  const handleParseRaw = async () => {
    if (!pastedText.trim()) return;
    setPasteLoading(true);
    setError(null);
    try {
      const res = await parseStarlinkCdm(pastedText.trim());
      setCdmData(res);
      setSelectedId(res.parsed.cdm_id || "Pasted CDM");
      setShowPaste(false);
      setTab("overview");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Failed to parse CDM text");
    } finally {
      setPasteLoading(false);
    }
  };

  // Handle mTLS test
  const handleTestConnection = async () => {
    setTestingConn(true);
    setTestResult(null);
    try {
      const r = await testStarlinkConnection();
      setTestResult(r);
    } catch (e) {
      setTestResult({
        connected: false,
        status_code: null,
        message: e instanceof Error ? e.message : "Handshake error",
        target_url: status?.base_url ?? "https://space-safety.starlink.com/api/v1",
      });
    } finally {
      setTestingConn(false);
    }
  };

  const currentCdmId = cdmData?.parsed.cdm_id || selectedId;
  const curlCmd = `curl --key client.key --cert client.crt -L -X GET '${status?.base_url ?? "https://space-safety.starlink.com/api/v1"}/cdm/${encodeURIComponent(
    currentCdmId,
  )}' -H 'Accept: text/plain'`;

  const copyToClipboard = (text: string, type: "curl" | "kvn") => {
    void navigator.clipboard.writeText(text);
    if (type === "curl") {
      setCopiedCurl(true);
      setTimeout(() => setCopiedCurl(false), 2000);
    } else {
      setCopiedKvn(true);
      setTimeout(() => setCopiedKvn(false), 2000);
    }
  };

  // Inspect in 3D scene
  const handleInspectIn3D = () => {
    if (!cdmData) return;
    if (onFocusConjunction) {
      onFocusConjunction(cdmData.evaluation.conjunction);
    } else if (onInspectObject && cdmData.parsed.object1.norad) {
      onInspectObject(cdmData.parsed.object1.norad);
    }
  };

  const parsed = cdmData?.parsed;
  const evalData = cdmData?.evaluation;
  const isHighRisk = (parsed?.collision_probability ?? 0) >= 1e-4;

  return (
    <EdgePanel
      side="right"
      label="Starlink Safety"
      icon={Satellite}
      open={open}
      onToggle={onToggle}
      top={top}
      panelTop={panelTop}
      badge={
        isHighRisk ? (
          <span className="flex h-2 w-2 rounded-full bg-rose shadow-[0_0_8px_rgba(224,112,122,0.8)]" />
        ) : undefined
      }
    >
      <div className="space-y-4 text-ivory">
        {/* Header Strip */}
        <div className="flex items-center justify-between border-b border-white/10 pb-3">
          <div>
            <h2 className="font-serif text-[20px] font-semibold tracking-tight text-ivory">Starlink Space Safety</h2>
            <div className="text-[13px] text-muted">SpaceX Operator CDM API (mTLS)</div>
          </div>
          <div className="text-right">
            {status?.configured ? (
              <span
                className="inline-flex items-center gap-1 rounded-full border border-gold/30 bg-gold/10 px-2.5 py-0.5 text-[12px] font-medium text-gold"
                title="mTLS client.crt & client.key active"
              >
                <Lock className="h-3 w-3" /> mTLS Active
              </span>
            ) : (
              <span
                className="inline-flex items-center gap-1 rounded-full border border-amber/30 bg-amber/10 px-2.5 py-0.5 text-[12px] font-medium text-amber"
                title="No client.crt/key found. Serving sample CDMs & local parsing."
              >
                <Shield className="h-3 w-3" /> Sample / Offline
              </span>
            )}
          </div>
        </div>

        {/* Query Input Bar */}
        <div className="space-y-2">
          <label className="text-[13px] uppercase tracking-wider text-muted">Query Starlink CDM ID</label>
          <div className="flex gap-2">
            <input
              type="text"
              value={inputCdmId}
              onChange={(e) => setInputCdmId(e.target.value)}
              placeholder="e.g. CDM-20261010-001 or UUID"
              className="min-w-0 flex-1 rounded-lg border border-white/15 bg-black/40 px-3 py-1.5 font-mono text-[14px] text-ivory placeholder-white/30 focus:border-gold focus:outline-none"
              onKeyDown={(e) => {
                if (e.key === "Enter" && inputCdmId.trim()) {
                  void loadCdm(inputCdmId);
                }
              }}
            />
            <button
              type="button"
              onClick={() => inputCdmId.trim() && void loadCdm(inputCdmId)}
              disabled={loading || !inputCdmId.trim()}
              className="flex shrink-0 items-center gap-1.5 rounded-lg border border-gold/40 bg-gold/15 px-3 py-1.5 text-[13px] font-medium text-gold transition-colors hover:bg-gold/25 disabled:opacity-40"
            >
              {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
              Fetch
            </button>
          </div>
        </div>

        {/* Quick Samples Switcher */}
        <div>
          <div className="mb-1.5 flex items-center justify-between text-[12px] text-muted">
            <span>PRE-LOADED STARLINK SCENARIOS</span>
            <button
              type="button"
              onClick={() => setShowPaste((p) => !p)}
              className="text-gold underline-offset-2 hover:underline"
            >
              {showPaste ? "Cancel paste" : "Paste raw KVN"}
            </button>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {samples.map((s) => {
              const active = selectedId === s.id;
              const isAlert = s.id.includes("cosmos");
              return (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => void loadCdm(s.id)}
                  className={`rounded-md border px-2.5 py-1 text-left text-[12px] transition-colors ${
                    active
                      ? "border-gold bg-gold/20 font-medium text-gold"
                      : "border-white/10 bg-white/5 text-ivory/80 hover:border-white/20 hover:text-ivory"
                  }`}
                >
                  <div className="flex items-center gap-1">
                    {isAlert && <span className="h-1.5 w-1.5 rounded-full bg-rose" />}
                    <span>{s.title.split("(")[0].trim()}</span>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* Paste KVN Drawer */}
        {showPaste && (
          <div className="rounded-lg border border-gold/30 bg-black/60 p-3 space-y-2">
            <div className="flex items-center justify-between text-[13px] text-gold">
              <span>Paste CCSDS CDM (KVN text or JSON)</span>
            </div>
            <textarea
              rows={5}
              value={pastedText}
              onChange={(e) => setPastedText(e.target.value)}
              placeholder="CCSDS_CDM_VERS = 1.0&#10;TCA = 2026-10-15T12:00:00Z&#10;MISS_DISTANCE = 350.0 [m]&#10;..."
              className="w-full rounded border border-white/15 bg-black/80 p-2 font-mono text-[12px] text-ivory placeholder-white/25 focus:border-gold focus:outline-none"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowPaste(false)}
                className="px-2.5 py-1 text-[12px] text-muted hover:text-ivory"
              >
                Close
              </button>
              <button
                type="button"
                onClick={() => void handleParseRaw()}
                disabled={pasteLoading || !pastedText.trim()}
                className="flex items-center gap-1 rounded bg-gold/20 border border-gold/40 px-3 py-1 text-[12px] font-medium text-gold hover:bg-gold/30 disabled:opacity-40"
              >
                {pasteLoading && <Loader2 className="h-3 w-3 animate-spin" />} Parse & Evaluate
              </button>
            </div>
          </div>
        )}

        {/* Error message */}
        {error && (
          <div className="flex items-start gap-2 rounded-lg border border-rose/30 bg-rose/10 p-3 text-[13px] text-rose">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="space-y-1">
              <div>{error}</div>
              {!status?.configured && (
                <div className="text-[12px] text-ivory/80">
                  Tip: Select one of the pre-loaded scenarios above or place client.crt & client.key in backend/.
                </div>
              )}
            </div>
          </div>
        )}

        {/* Panel View Tabs */}
        {parsed && (
          <div className="border-b border-white/10 pb-1">
            <div className="flex gap-4 text-[14px]">
              {(
                [
                  { id: "overview", label: "Overview" },
                  { id: "telemetry", label: "Telemetry & Orbit" },
                  { id: "raw", label: "Raw CCSDS" },
                  { id: "mtls", label: "mTLS Config" },
                ] as const
              ).map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setTab(t.id)}
                  className={`pb-1 transition-colors ${
                    tab === t.id
                      ? "border-b-2 border-gold font-medium text-gold"
                      : "text-muted hover:text-ivory"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* TAB 1: OVERVIEW */}
        {parsed && tab === "overview" && (
          <div className="space-y-4">
            {/* Top Metrics Cards */}
            <div className="grid grid-cols-2 gap-2">
              <div className="rounded-lg border border-white/10 bg-white/5 p-3">
                <div className="text-[12px] text-muted">Miss Distance</div>
                <div className="font-mono text-[22px] font-semibold text-ivory">
                  {parsed.miss_distance_m < 1000
                    ? `${parsed.miss_distance_m.toFixed(1)} m`
                    : `${parsed.miss_distance_km.toFixed(3)} km`}
                </div>
                <div className="text-[11px] text-muted font-mono">
                  {parsed.miss_distance_km.toFixed(4)} km
                </div>
              </div>

              <div className="rounded-lg border border-white/10 bg-white/5 p-3">
                <div className="text-[12px] text-muted">Collision Probability (Pc)</div>
                <div
                  className={`font-mono text-[22px] font-semibold ${
                    isHighRisk ? "text-rose" : parsed.collision_probability >= 1e-6 ? "text-gold" : "text-ivory"
                  }`}
                >
                  {fmtPc(parsed.collision_probability)}
                </div>
                <div className="text-[11px] text-muted">{parsed.collision_probability_method}</div>
              </div>

              <div className="rounded-lg border border-white/10 bg-white/5 p-3">
                <div className="text-[12px] text-muted">Relative Velocity</div>
                <div className="font-mono text-[20px] font-semibold text-ivory">
                  {parsed.relative_speed_kms.toFixed(2)} km/s
                </div>
                <div className="text-[11px] text-muted font-mono">{parsed.relative_speed_ms.toFixed(0)} m/s</div>
              </div>

              <div className="rounded-lg border border-white/10 bg-white/5 p-3">
                <div className="text-[12px] text-muted">Time of Closest Approach</div>
                <div className="font-mono text-[16px] font-medium text-ivory">
                  {fmtCountdown(parsed.tca_utc, now)}
                </div>
                <div className="text-[11px] text-muted font-mono truncate" title={parsed.tca_utc}>
                  {parsed.tca_utc.slice(5, 16).replace("T", " ")} UTC
                </div>
              </div>
            </div>

            {/* Decision Recommendation */}
            {evalData?.decision && (
              <div className="rounded-lg border border-white/10 bg-black/40 p-3 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-[13px] font-medium text-muted">Recommendation</span>
                  <DecisionBadge d={evalData.decision} />
                </div>
                <div className="text-[14px] text-ivory leading-snug">
                  {evalData.decision.headline}
                </div>
                {evalData.decision.reasons && evalData.decision.reasons.length > 0 && (
                  <div className="text-[12px] text-muted">
                    {evalData.decision.reasons.join(". ")}
                  </div>
                )}
                {evalData.ai_risk.ai_p_high !== undefined && (
                  <div className="flex items-center justify-between border-t border-white/10 pt-2 text-[12px]">
                    <span className="text-muted">AI Risk Model (ESA trained)</span>
                    <span className="font-mono font-medium text-gold">
                      {(evalData.ai_risk.ai_p_high * 100).toFixed(1)}% high-risk prob
                    </span>
                  </div>
                )}
              </div>
            )}

            {/* Objects Comparison */}
            <div className="space-y-2">
              <SectionTitle>Involved Objects</SectionTitle>

              {/* Object 1 (Starlink) */}
              <div className="rounded-lg border border-white/10 bg-white/5 p-3 space-y-1">
                <div className="flex items-center justify-between">
                  <div className="font-semibold text-[15px] text-gold">{parsed.object1.name}</div>
                  <TypeBadge type={objectType({ object_type: parsed.object1.object_type } as CatalogEntry)} />
                </div>
                <div className="flex justify-between text-[13px] text-muted">
                  <span>NORAD {parsed.object1.norad ?? "—"} · {parsed.object1.int_designator || "LEO"}</span>
                  <span className="text-ice">Maneuverable: {parsed.object1.maneuverable}</span>
                </div>
                <div className="text-[12px] text-muted">
                  Operator: {parsed.object1.operator}
                </div>
              </div>

              {/* Object 2 (Threat) */}
              <div className="rounded-lg border border-white/10 bg-white/5 p-3 space-y-1">
                <div className="flex items-center justify-between">
                  <div className="font-semibold text-[15px] text-ivory">{parsed.object2.name}</div>
                  <TypeBadge type={objectType({ object_type: parsed.object2.object_type } as CatalogEntry)} />
                </div>
                <div className="flex justify-between text-[13px] text-muted">
                  <span>NORAD {parsed.object2.norad ?? "—"} · {parsed.object2.int_designator || "Tracked"}</span>
                  <span>Maneuverable: {parsed.object2.maneuverable}</span>
                </div>
                <div className="text-[12px] text-muted">
                  Operator: {parsed.object2.operator}
                </div>
              </div>
            </div>

            {/* Action Buttons */}
            <div className="pt-2 flex flex-col gap-2">
              <button
                type="button"
                onClick={handleInspectIn3D}
                className="flex w-full items-center justify-center gap-2 rounded-lg border border-gold/40 bg-gold/15 py-2 text-[14px] font-medium text-gold transition-colors hover:bg-gold/25"
              >
                <Satellite className="h-4 w-4" /> Inspect in 3D Scene
              </button>

              <div className="text-[12px] text-center text-muted">
                CDM Source: <span className="font-mono text-ivory">{cdmData.source.toUpperCase()}</span>
                {parsed.originator && ` · ${parsed.originator}`}
              </div>
            </div>
          </div>
        )}

        {/* TAB 2: TELEMETRY & COVARIANCE */}
        {parsed && tab === "telemetry" && (
          <div className="space-y-4">
            {/* Relative RTN Geometry */}
            <div className="rounded-lg border border-white/10 bg-white/5 p-3 space-y-2">
              <SectionTitle>Relative Position at TCA (RTN Frame)</SectionTitle>
              <div className="grid grid-cols-3 gap-2 font-mono text-center">
                <div className="rounded bg-black/40 p-2">
                  <div className="text-[11px] text-muted">Radial (R)</div>
                  <div className="text-[15px] text-ivory">
                    {(parsed.relative_position_rtn_km.radial * 1000).toFixed(1)} m
                  </div>
                </div>
                <div className="rounded bg-black/40 p-2">
                  <div className="text-[11px] text-muted">In-Track (T)</div>
                  <div className="text-[15px] text-ivory">
                    {(parsed.relative_position_rtn_km.in_track * 1000).toFixed(1)} m
                  </div>
                </div>
                <div className="rounded bg-black/40 p-2">
                  <div className="text-[11px] text-muted">Cross-Track (N)</div>
                  <div className="text-[15px] text-ivory">
                    {(parsed.relative_position_rtn_km.cross_track * 1000).toFixed(1)} m
                  </div>
                </div>
              </div>
            </div>

            {/* 1-Sigma Covariance Uncertainties */}
            <div className="rounded-lg border border-white/10 bg-white/5 p-3 space-y-2">
              <SectionTitle>1-Sigma Position Covariance (RTN)</SectionTitle>

              <div className="space-y-2">
                <div>
                  <div className="text-[13px] font-medium text-gold">{parsed.object1.name} (Starlink)</div>
                  <div className="grid grid-cols-3 gap-2 font-mono text-center text-[13px]">
                    <div className="bg-black/40 p-1.5 rounded">
                      <div className="text-[10px] text-muted">σR</div>
                      <div>{(parsed.object1.sigma_rtn_km.radial * 1000).toFixed(1)} m</div>
                    </div>
                    <div className="bg-black/40 p-1.5 rounded">
                      <div className="text-[10px] text-muted">σT</div>
                      <div>{(parsed.object1.sigma_rtn_km.in_track * 1000).toFixed(1)} m</div>
                    </div>
                    <div className="bg-black/40 p-1.5 rounded">
                      <div className="text-[10px] text-muted">σN</div>
                      <div>{(parsed.object1.sigma_rtn_km.cross_track * 1000).toFixed(1)} m</div>
                    </div>
                  </div>
                </div>

                <div>
                  <div className="text-[13px] font-medium text-ivory">{parsed.object2.name}</div>
                  <div className="grid grid-cols-3 gap-2 font-mono text-center text-[13px]">
                    <div className="bg-black/40 p-1.5 rounded">
                      <div className="text-[10px] text-muted">σR</div>
                      <div>{(parsed.object2.sigma_rtn_km.radial * 1000).toFixed(1)} m</div>
                    </div>
                    <div className="bg-black/40 p-1.5 rounded">
                      <div className="text-[10px] text-muted">σT</div>
                      <div>{(parsed.object2.sigma_rtn_km.in_track * 1000).toFixed(1)} m</div>
                    </div>
                    <div className="bg-black/40 p-1.5 rounded">
                      <div className="text-[10px] text-muted">σN</div>
                      <div>{(parsed.object2.sigma_rtn_km.cross_track * 1000).toFixed(1)} m</div>
                    </div>
                  </div>
                </div>

                <div className="flex justify-between border-t border-white/10 pt-2 text-[13px]">
                  <span className="text-muted">Combined 1-σ Uncertainty:</span>
                  <span className="font-mono text-ivory font-medium">
                    {(parsed.combined_sigma_km * 1000).toFixed(1)} m ({parsed.combined_sigma_km.toFixed(3)} km)
                  </span>
                </div>
              </div>
            </div>

            {/* State Vectors */}
            <div className="rounded-lg border border-white/10 bg-white/5 p-3 space-y-2">
              <SectionTitle>State Vectors at TCA ({parsed.object1.ref_frame})</SectionTitle>
              <div className="space-y-1.5 text-[12px] font-mono">
                <div className="text-gold font-sans font-medium">{parsed.object1.name}:</div>
                <div className="text-muted">
                  r: [{parsed.object1.position_km.x.toFixed(1)}, {parsed.object1.position_km.y.toFixed(1)}, {parsed.object1.position_km.z.toFixed(1)}] km
                </div>
                <div className="text-muted">
                  v: [{parsed.object1.velocity_kms.x.toFixed(2)}, {parsed.object1.velocity_kms.y.toFixed(2)}, {parsed.object1.velocity_kms.z.toFixed(2)}] km/s
                </div>

                <div className="text-ivory font-sans font-medium pt-1">{parsed.object2.name}:</div>
                <div className="text-muted">
                  r: [{parsed.object2.position_km.x.toFixed(1)}, {parsed.object2.position_km.y.toFixed(1)}, {parsed.object2.position_km.z.toFixed(1)}] km
                </div>
                <div className="text-muted">
                  v: [{parsed.object2.velocity_kms.x.toFixed(2)}, {parsed.object2.velocity_kms.y.toFixed(2)}, {parsed.object2.velocity_kms.z.toFixed(2)}] km/s
                </div>
              </div>
            </div>
          </div>
        )}

        {/* TAB 3: RAW CCSDS KVN */}
        {parsed && tab === "raw" && (
          <div className="space-y-3">
            <div className="flex items-center justify-between text-[13px]">
              <span className="text-muted">CCSDS 508.0-B-1 KVN</span>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => copyToClipboard(curlCmd, "curl")}
                  className="flex items-center gap-1 rounded border border-white/15 bg-white/5 px-2.5 py-1 text-[12px] text-ivory hover:text-gold"
                >
                  {copiedCurl ? <Check className="h-3.5 w-3.5 text-gold" /> : <Terminal className="h-3.5 w-3.5" />}
                  {copiedCurl ? "Copied curl" : "Copy curl"}
                </button>
                <button
                  type="button"
                  onClick={() => copyToClipboard(cdmData.raw_text, "kvn")}
                  className="flex items-center gap-1 rounded border border-white/15 bg-white/5 px-2.5 py-1 text-[12px] text-ivory hover:text-gold"
                >
                  {copiedKvn ? <Check className="h-3.5 w-3.5 text-gold" /> : <Copy className="h-3.5 w-3.5" />}
                  {copiedKvn ? "Copied" : "Copy text"}
                </button>
              </div>
            </div>

            <div className="relative max-h-[360px] overflow-auto rounded-lg border border-white/10 bg-black/70 p-3 font-mono text-[12px] text-ivory/90 leading-relaxed">
              <pre className="whitespace-pre-wrap">{cdmData.raw_text}</pre>
            </div>

            <div className="rounded border border-white/10 bg-white/5 p-2.5 text-[12px] text-muted">
              <div>Equivalent CLI request:</div>
              <code className="block mt-1 text-[11px] font-mono text-gold break-all">{curlCmd}</code>
            </div>
          </div>
        )}

        {/* TAB 4: mTLS CONFIGURATION */}
        {tab === "mtls" && (
          <div className="space-y-3 text-[13px]">
            <div className="rounded-lg border border-white/10 bg-white/5 p-3 space-y-2">
              <SectionTitle>SpaceX mTLS Authentication</SectionTitle>
              <div className="text-muted leading-relaxed">
                Access to the Starlink Space Safety platform requires mutual TLS (mTLS) with client certificates issued by
                SpaceX.
              </div>

              <div className="space-y-1.5 pt-1">
                <Row
                  label="Client Certificate"
                  value={status?.cert_found ? (
                    <span className="flex items-center gap-1 text-gold">
                      <CheckCircle2 className="h-3.5 w-3.5" /> Present
                    </span>
                  ) : (
                    <span className="text-amber">Missing (client.crt)</span>
                  )}
                />
                <Row
                  label="Private Key"
                  value={status?.key_found ? (
                    <span className="flex items-center gap-1 text-gold">
                      <CheckCircle2 className="h-3.5 w-3.5" /> Present
                    </span>
                  ) : (
                    <span className="text-amber">Missing (client.key)</span>
                  )}
                />
                <Row label="API Base URL" value={status?.base_url ?? DEFAULT_STARLINK_URL} />
              </div>
            </div>

            <div className="rounded-lg border border-white/10 bg-white/5 p-3 space-y-2">
              <SectionTitle>Connection Handshake Test</SectionTitle>
              <button
                type="button"
                onClick={() => void handleTestConnection()}
                disabled={testingConn}
                className="flex w-full items-center justify-center gap-2 rounded-lg border border-gold/40 bg-gold/15 py-1.5 text-[13px] font-medium text-gold hover:bg-gold/25 disabled:opacity-40"
              >
                {testingConn ? <Loader2 className="h-4 w-4 animate-spin" /> : <Zap className="h-4 w-4" />}
                Test mTLS Handshake
              </button>

              {testResult && (
                <div
                  className={`rounded p-2.5 text-[12px] ${
                    testResult.connected ? "border border-gold/30 bg-gold/10 text-gold" : "border border-amber/30 bg-amber/10 text-amber"
                  }`}
                >
                  <div className="font-semibold">{testResult.connected ? "Handshake Successful" : "Handshake Info"}</div>
                  <div>{testResult.message}</div>
                  {testResult.latency_ms !== undefined && (
                    <div className="font-mono text-[11px] mt-1">Latency: {testResult.latency_ms} ms</div>
                  )}
                </div>
              )}
            </div>

            <div className="rounded-lg border border-white/10 bg-white/5 p-3 space-y-1.5 text-[12px] text-muted">
              <div className="font-semibold text-ivory">How to obtain operator credentials:</div>
              <div>1. Generate a Certificate Signing Request (CSR) and private key.</div>
              <div>2. Email SpaceX onboarding at: <span className="text-gold font-mono">{status?.onboarding_email ?? "space-safety-onboarding@spacex.com"}</span></div>
              <div>3. Place your signed <code className="text-ivory">client.crt</code> and <code className="text-ivory">client.key</code> in <code className="text-ivory">backend/</code> or configure <code className="text-ivory">STARLINK_CLIENT_CERT_PATH</code>.</div>
            </div>
          </div>
        )}
      </div>
    </EdgePanel>
  );
}

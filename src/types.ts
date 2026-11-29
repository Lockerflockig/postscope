export interface FlowSummary {
  id: number;
  session_id: number;
  ts: number;
  method: string;
  scheme: string;
  host: string;
  port: number;
  path: string;
  query: string;
  endpoint: string;
  req_ctype: string;
  req_size: number;
  status: number | null;
  reason: string | null;
  resp_ctype: string | null;
  resp_size: number | null;
  duration_ms: number | null;
  error: string | null;
  prev_id: number | null;
  dt_prev_ms: number | null;
  repeat: boolean; // same body/query as the previous request of this endpoint
  rules: string[]; // names (+ detail) of the rules that changed this flow
  comment: string | null; // user note, exported in reports
  kind: "http" | "ws"; // ws = one WebSocket message (method "WS↑" client→server, "WS↓" server→client)
}

export type BodyKind =
  | "json" | "form" | "multipart" | "text" | "image" | "binary" | "empty" | "not_stored" | "pending";

export interface BodyView {
  kind: BodyKind;
  size?: number;
  ctype?: string;
  truncated?: boolean;
  data?: unknown;
  text?: string;
  base64?: string;
  preview_truncated?: boolean;
}

export interface FlowDetail extends FlowSummary {
  http_version: string;
  req_headers: [string, string][];
  resp_headers: [string, string][];
  resp_ts: number | null;
  req_truncated: number;
  resp_truncated: number;
  ws_conn: string | null;
  // unedited parts of a flow that was edited while intercepted
  original: {
    request?: { method: string; url: string; headers: [string, string][]; ctype: string; body: BodyView };
    response?: { status: number; reason: string; headers: [string, string][]; ctype: string; body: BodyView };
  };
  request_body: BodyView;
  response_body: BodyView;
}

export interface Session {
  id: number;
  name: string;
  created: number;
  note: string;
  flow_count: number;
}

export interface Settings {
  proxy_port: number;
  api_port: number;
  upstream_insecure: boolean;
  capture: {
    enabled: boolean;
    methods: string[];
    include: string[];
    exclude: string[];
    store_responses: boolean;
    websocket: boolean;
    ws_directions: "both" | "client" | "server";
    ws_skip_ping: boolean;
    max_body_bytes: number;
  };
  browser: { kind: "chromium" | "firefox"; path: string; profile_dir: string; extra_args: string; start_url: string; cdp_port: number };
  throttle: { latency_ms: number; down_kbs: number; up_kbs: number };
  intercept_timeout_s: number;
  repeat: { highlight: boolean; ignore_timestamps: boolean; ignore_keys: string[] };
  ui: { mask_headers: boolean; mask_list: string[]; tree_expand_depth: number };
}

export interface Status {
  app: string;
  version: string;
  proxy_port: number;
  api_port: number;
  proxy_running: boolean;
  proxy_error: string | null;
  current_session_id: number;
  capture_enabled: boolean;
  data_dir: string;
  ca_available: boolean;
}

export interface HistoryEntry {
  id: number;
  session_id: number;
  ts: number;
  status: number | null;
  session_name: string;
}

export type RuleAction = "intercept" | "block" | "respond" | "delay" | "bandwidth" | "fail" | "truncate";
export type RulePhase = "request" | "response";

export interface Rule {
  id?: number;
  position?: number;
  name: string;
  enabled: boolean;
  methods: string[]; // empty = all
  pattern: string; // same syntax as the capture filter; empty = all URLs
  phase: RulePhase;
  action: RuleAction;
  params: Record<string, string | number>;
}

/** A flow held by an intercept rule, waiting for a decision in the UI. */
export interface Intercept {
  id: number;
  phase: "request" | "response";
  rule: string;
  created: number; // unix seconds
  timeout_s: number; // 0 = never
  method: string;
  url: string;
  status?: number;
  reason?: string;
  headers: [string, string][];
  body: string | null; // null = binary, not editable
  binary: boolean;
  size: number;
}

/** Network throttling of the Chromium test browser (CDP). */
export interface ThrottleStatus {
  preset: "off" | "offline" | "slow3g" | "fast3g" | "custom";
  conditions: { offline: boolean; latency: number; downloadThroughput: number; uploadThroughput: number } | null;
  tabs: number; // controlled browser tabs
  error: string | null;
}

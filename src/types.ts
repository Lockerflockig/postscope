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
  is_baseline: boolean; // fixed comparison reference of its endpoint
  client: string | null; // IP of another device (LAN mode); null = this PC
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

/** Phases of one request in ms (core: capture.timings) */
export interface Timings {
  queued?: number; // direct mode: waiting in the browser (connection limit, priorities)
  dns?: number; // direct mode: name resolution
  blocked?: number;
  connect?: number;
  tls?: number;
  upload?: number;
  wait?: number;
  download?: number;
  reused?: boolean;
}

export interface SequenceStatus {
  items: { name: string; note: string; rules: number; netsim: boolean; throttle: string | null; settings: boolean }[];
  index: number; // active scenario, -1 = not running
  running: boolean;
  busy: boolean; // activating a scenario (e.g. waiting for the password prompt)
  use_settings: boolean;
  auto: { script_id: number; wait_s: number } | null;
  sessions: Record<string, number>; // item index -> session id
  notes: Record<string, string[]>; // item index -> problems while activating
  error: string | null;
}

export interface FlowDetail extends FlowSummary {
  timings: Timings | null;
  http_version: string;
  req_headers: [string, string][];
  resp_headers: [string, string][];
  resp_ts: number | null;
  req_truncated: number;
  resp_truncated: number;
  ws_conn: string | null;
  baseline_id: number | null; // baseline of this flow's endpoint, if one is set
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
  upstream_proxy: string; // "http://host:port", empty = direct
  upstream_auth: string; // "user:password"
  lan_access: boolean; // proxy reachable from devices in the local network
  capture: {
    enabled: boolean;
    methods: string[];
    include: string[];
    exclude: string[];
    store_responses: boolean;
    websocket: boolean;
    ws_directions: "both" | "client" | "server";
    ws_skip_ping: boolean;
    graphql: boolean; // group GraphQL requests per operation
    max_body_bytes: number;
  };
  browser: { kind: "chromium" | "firefox"; path: string; profile_dir: string; extra_args: string; start_url: string; cdp_port: number; mode: "proxy" | "direct" };
  throttle: { latency_ms: number; down_kbs: number; up_kbs: number; packet_level: boolean };
  // pass bodies through while they arrive (flows with a rule of that phase stay buffered)
  streaming: { responses: boolean; responses_min_kb: number; requests: boolean; requests_min_kb: number };
  intercept_timeout_s: number;
  repeat: { highlight: boolean; ignore_timestamps: boolean; ignore_keys: string[] };
  ui: {
    mask_headers: boolean;
    mask_list: string[];
    tree_expand_depth: number;
    language: "en" | "de";
    time_zone: string; // "local", "UTC" or IANA name
    date_format: "iso" | "eu" | "us";
    show_ms: boolean;
  };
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
  direct?: { active: boolean; connected: boolean }; // recording of a direct-mode browser via DevTools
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

export type RuleAction =
  | "intercept" | "block" | "respond" | "delay" | "bandwidth" | "fail" | "drop_response" | "truncate"
  | "headers" | "replace" | "redirect" | "cut_upload" | "network_switch";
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
  // shape depends on the action (see DEFAULT_PARAMS in core/postscope/rules.py)
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  params: Record<string, any>;
  max_hits?: number; // switches itself off after this many hits (0 = unlimited)
  hits?: number;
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

/** Network presets: Chromium throttling (CDP) or, in packet mode, a packet simulation profile. */
export interface ThrottleStatus {
  preset: "off" | "offline" | "slow3g" | "fast3g" | "custom";
  conditions: { offline: boolean; latency: number; downloadThroughput: number; uploadThroughput: number } | null;
  tabs: number; // controlled browser tabs
  error: string | null;
  backend: "cdp" | "netem";
  notice?: string | null; // e.g. packet level not possible, running via Chromium instead
  offline_s?: number; // flight mode of a rule (outage "offline" / network switch) still running
}

// ---------- test automation ----------
export type StepAction =
  | "goto" | "wait" | "click" | "type" | "select" | "press" | "clear" | "hover"
  | "scroll" | "scroll_to" | "read" | "read_attr" | "eval" | "assert";

export interface Step {
  action: StepAction;
  selectors?: string[]; // CSS or XPath (starts with / or (); tried in order
  url?: string;
  ms?: number;
  count?: number;
  text?: string;
  secret?: boolean; // typed into a password field
  value?: string;
  key?: string;
  mods?: string[];
  y?: number;
  attr?: string;
  script?: string;
  label?: string; // what the user saw (button text, field name)
}

export interface RunConfig {
  repeat: number;
  pause_ms: number;
  step_delay_ms: number;
  timeout_ms: number;
  stop_on_error: boolean;
  session_per_run: boolean;
}

export interface TestScript {
  id: number;
  name: string;
  created: number;
  updated: number;
  steps: Step[];
  settings: Partial<RunConfig>;
}

export interface AutomationStatus {
  mode: "idle" | "recording" | "running";
  script_id: number | null;
  progress: { run: number; runs: number; step: number; steps: number; run_id: number } | null;
  error: string | null;
}

export interface StepResult {
  i: number;
  action: StepAction;
  what: string;
  ok: boolean;
  ms: number;
  error?: string;
  value?: unknown;
  screenshot?: string | null; // jpeg base64, only on errors
}

export interface TestRun {
  id: number;
  script_id: number;
  started: number;
  finished: number | null;
  status: "running" | "ok" | "error" | "stopped";
  config: RunConfig;
  results: { run: number; session_id: number | null; started: number; finished?: number; ok: boolean; steps: StepResult[] }[];
}

// ---------- packet simulation (Linux tc netem) ----------
export interface NetSimProfile {
  latency_ms: number; // added round-trip time
  jitter_ms: number;
  loss_pct: number; // per direction
  burst: boolean;
  burst_len: number;
  dup_pct: number;
  reorder_pct: number;
  rate_kbit: number; // download, 0 = unlimited
  rate_up_kbit: number; // upload, 0 = unlimited
  keep_order: boolean; // jitter without reordering
  slot_ms: number; // packets leave in bursts (Wi-Fi/LTE), 0 = off
  buffer_ms: number; // queue size as time at the rate, 0 = unlimited
  vary_pct: number; // drift of bandwidth and latency (random walk, +- %)
  vary_every_s: number;
  trace: NetSimTrace | null; // recorded network trace, replayed in a loop
  outage_every_min_s: number;
  outage_every_max_s: number;
  outage_min_s: number;
  outage_max_s: number;
  outage_longtail: boolean; // durations mostly short, now and then long (bounded Pareto)
  wake_idle_s: number; // radio wake-up: after this many idle seconds …
  wake_ms: number; // … the first packets wait this long (0 = off)
  hosts: NetSimHost[]; // single hosts with their own values (Linux, nft-cgroup)
  dns: NetSimDns | null; // DNS faults (null = off)
}

/** DNS faults: queries of the core / test browser go through a resolver in the root helper. */
export interface NetSimDns {
  delay_ms: number;
  jitter_ms: number;
  fail_pct: number;
  fail_mode: "nxdomain" | "servfail" | "timeout";
  ttl_s: number; // cap the TTL of the answers, 0 = unchanged
  hosts: string[]; // name patterns, empty = every name
}

export interface NetSimDnsStats {
  queries: number;
  delayed: number;
  failed: number;
  upstream_errors: number;
}

/** Host entry of the packet simulation: traffic to matching hosts gets these values instead. */
export interface NetSimHost {
  pattern: string; // host name, * and ? as wildcards, e.g. api.example.com or *.cdn.example.net
  latency_ms: number;
  jitter_ms: number;
  loss_pct: number;
  rate_kbit: number;
  rate_up_kbit: number;
}

/** points: [down_kbit, up_kbit, rtt_ms, loss_pct], -1 = keep the profile value */
export interface NetSimTrace {
  step_ms: number;
  points: number[][];
}

export interface NetSimStatus {
  available: boolean;
  missing: string[];
  running: boolean;
  starting: boolean;
  profile: NetSimProfile | null;
  draft: NetSimProfile | null; // from an imported scenario, not started yet
  interfaces: string[];
  mode: string;
  outage_left_s: number;
  current: { rate_kbit: number; rate_up_kbit: number; latency_ms: number; loss_pct: number } | null; // trace/drift now
  radio_asleep?: boolean; // radio wake-up: idle or waking up
  dns?: { active: boolean; bypass: boolean; port?: number } | null; // DNS faults set up
  dns_stats?: NetSimDnsStats | null;
  error: string | null;
  presets: Record<string, Partial<NetSimProfile>>;
}

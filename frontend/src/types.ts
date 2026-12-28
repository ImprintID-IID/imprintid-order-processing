export type Me = {
  id: string; username: string; full_name: string; email: string | null; role: string; role_label: string;
  permissions: string[]; last_login_at: string | null; preferences: Partial<Prefs>; color: number | null; photo: number | null;
};
export type Config = { max_files: number; max_file_mb: number; idle_minutes: number; time_zone: string; simulated: boolean };
export type AuthState = { step: 'mfa_code' | 'change_password' | 'mfa_setup' | 'done'; full_name: string; user?: Me; config?: Config; recovery_codes?: string[] };

export type Period = { k: string; a?: string; b?: string };
export type OrderFilters = {
  per: Period; q: string; status: string[]; vendor: string[]; priority: string[]; source: string; customer: string; po: string; so: string; batch: string; who: string;
};
export type Prefs = {
  theme: 'light' | 'dark' | 'system'; nav: boolean; density: 'compact' | 'roomy'; pageSize: number; hide: string[];
  views: { n: string; f: OrderFilters }[]; dflt: OrderFilters | null; users: 'cards' | 'list'; toast: { completed: boolean; needs_review: boolean; failed: boolean };
};

export type OrderRow = {
  id: string; reference: string; batch: string; status: string; priority: number; po_number: string | null;
  customer_no: string | null; customer_name: string | null; customer_email: string; vendor: string | null;
  so_number: string | null; so_url: string | null; order_value: number | null; created_at: string; updated_at: string;
  completed_at: string | null; processing_ms: number; submitted_by: string; owner: string; owner_id: string; filename: string;
  extension: string; source: string; failure_message: string | null; can_retry: boolean; can_cancel: boolean; questions: string[];
};
export type Choice = { code: string; label: string; detail: string };
export type Line = {
  line_no: number; raw_code: string; raw_description: string; raw_color: string; raw_size: string; quantity: number | null;
  po_unit_price: number | null; bc_unit_price: number | null; price_choice: string | null; imprint: string; item_no: string | null;
  item_description: string | null; item_source: string | null; variant_code: string | null; variant_source: string | null;
};
export type Issue = { id: string; kind: string; title: string; line_no: number | null; message: string; choices: Choice[] };
export type OrderDetail = OrderRow & {
  instructions: string; vendor_requested: string | null; ship_to: string | null; requested_delivery: string | null; text: string;
  read_method: string | null; attachments: string[]; lines: Line[]; issues: Issue[];
  history: { at: string; status: string; by: string | null; reason: string }[];
  notes: { id: number; at: string; by: string | null; text: string }[];
  similar: { id: string; so_number: string; po_number: string | null; at: string; value: number }[];
};

export type Summary = {
  submitted: number; completed: number; processing: number; queued: number; needs_review: number; failed: number; duplicates: number;
  cancelled: number; first_pass: number; first_pass_rate: number | null; value: number; average_ms: number | null; pages: number; resolved: number;
};
export type TrendPoint = { day: string; submitted: number; completed: number; first_pass: number; first_pass_rate: number | null; average_ms: number | null; resolved: number };
export type Insight = { summary: Summary; previous: Summary | null };
export type IssueCount = { kind: string; title: string; orders: number };
export type Performance = {
  summary: Summary; previous: Summary | null; vendors: (Summary & { vendor: string })[]; issues: IssueCount[];
  weeks: TrendPoint[]; hours: { hour: number; orders: number }[];
};
export type Report = Insight & {
  people: (Summary & { id: string; full_name: string })[]; vendors: (Summary & { vendor: string })[]; issues: IssueCount[]; retries: number;
};

export type Session = { id: string; created_at: string; last_seen_at: string; ip: string | null; user_agent: string | null; current?: boolean };
export type Account = {
  id: string; username: string; full_name: string; email: string | null; role: string; role_label: string;
  status: 'pending' | 'active' | 'locked' | 'deactivated' | 'deleted'; locked_by_admin: boolean; has_password: boolean; must_change_password: boolean;
  temporary_expires_at: string | null; mfa_enabled: boolean; sessions: number; last_login_at: string | null; created_at: string; color: number | null; photo: number | null; live_sessions?: Session[];
};
export type Activity = { id: number; at: string; actor: string | null; action: string; target_type: string | null; target: string | null; details: Record<string, any>; ip: string | null };
export type Note = { id: string; kind: string; text: string; order_id: string | null; at: string; read: boolean };
export type Notes = { items: Note[]; unread: number; to_review: number; running: number };
export type Team = Pick<Summary, 'submitted' | 'completed' | 'resolved' | 'first_pass_rate' | 'average_ms'>;
export type ProfileResults = { summary: Summary; previous: Summary | null; team: Team | null };
export type Profile = {
  days: TrendPoint[]; weeks: TrendPoint[]; week: ProfileResults; month: ProfileResults;
  highlights: { busiest: { day: string; count: number }; streak: { day: string; count: number } | null; fastest: { id: string; so_number: string; ms: number } | null; customer: { name: string; count: number } | null } | null;
};
export type Person = { id: string; full_name: string; color: number | null; photo: number | null };
export type Recent = { id: string; submitted: number; first_pass_rate: number | null; bars: number[] | null };

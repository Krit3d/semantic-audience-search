import type { Deal, Social } from '../data';

export interface CreatorRecord {
  id: string;
  accountid?: string | null;
  accountId?: string | null;
  handle?: string | null;
  username?: string | null;
  name?: string | null;
  Name?: string | null;
  platform?: string | null;
  Platform?: string | null;
  followers?: number | null;
  subscribers_count?: number | null;
  avgreach?: number | null;
  avgReach?: number | null;
  avg_reach?: number | null;
  er?: number | null;
  static_avg_er?: number | null;
  cpm?: number | null;
  niche?: string | null;
  category_path?: string | null;
  status?: string | null;
  hue?: number | null;
  dealscount?: number | null;
  dealsCount?: number | null;
  title?: string | null;
  source?: 'search' | 'manual' | string | null;
  search_query?: string | null;
  is_shortlisted?: boolean;
  account_status?: string | null;
  accountStatus?: string | null;
  email?: string | null;
  phone?: string | null;
  telegram_commercial?: string | null;
  telegram_personal?: string | null;
  telegram_verified_target?: string | null;
  telegram_verified_contacts?: Array<{ telegram_id: string; username: string; role: string; status: string }> | null;
  instagram?: string | null;
  whatsapp?: string | null;
}

export interface ManualCreatorPayload {
  platform: 'Instagram' | 'Telegram' | string;
  username: string;
  title?: string;
  subscribers_count?: number;
  telegram_commercial?: string;
  telegram_personal?: string;
  email?: string;
  phone?: string;
}

export interface CreatorPostItem {
  id: number;
  platform_content_id: string;
  text: string | null;
  published_at: string;
  views: number;
  likes: number;
  comments: number;
  shares: number;
  er: number;
  post_type: string;
  url: string | null;
}

export interface CreatorProfileDetail {
  id: string;
  platform: string;
  username: string | null;
  title: string;
  description: string | null;
  subscribers_count: number;
  static_avg_er: number;
  category_path: string | null;
  country: string | null;
  city: string | null;
  gender: string | null;
  status: string;
  profile_url: string;
  cpm: number;
  avg_reach: number;
  deals_count: number;
  posts: CreatorPostItem[];
  search_query: string | null;
  rating: string | null;
  roas: number | null;
  on_time: number | null;
  market_cpm: number | null;
  market_er: number | null;
  source?: 'search' | 'manual' | string | null;
  account_status?: string | null;
}

export interface LoginResponse {
  token: string;
  user: Record<string, unknown>;
}

export interface CreatorsResponse {
  data: CreatorRecord[];
  total: number;
}

export interface DealAuthorSummary {
  id: string;
  platform: string;
  username: string | null;
  title: string;
  subscribers_count: number | null;
  static_avg_er: number | null;
  category_path: string | null;
}

export interface FileUploadResponse {
  media_url: string;
  media_name: string;
  media_type: string;
  file_size: number;
}

export interface DealMessageItem {
  id: number;
  deal_id?: number | null;
  account_id?: string;
  sender_type: 'user' | 'creator' | 'system' | string;
  text?: string | null;
  is_read: boolean;
  created_at: string;
  channel_type?: string | null;
  channel_target?: string | null;
  external_message_id?: string | null;
  media_url?: string | null;
  media_name?: string | null;
  media_type?: string | null;
  thread_id?: number | null;
  sender_account_id?: number | null;
  provider_queue_id?: string | null;
  delivery_status?: 'pending' | 'queued' | 'sent' | 'failed' | 'cancelled' | null;
  edited_at?: string | null;
  deleted_at?: string | null;
}

export interface DealItem {
  id: number;
  user_id: number;
  account_id: string;
  title: string;
  parent_deal_id: number | null;
  stage: number;
  budget: number;
  type: string;
  brand_name: string | null;
  pub_date: string | null;
  terms: string | null;
  created_at: string;
  updated_at: string;
  author: DealAuthorSummary | null;
  last_message: DealMessageItem | null;
  unread_count: number;
  erid?: string | null;
  brand_id?: number | null;
  communication_state?: 'active' | 'interrupted' | 'recontact_required' | 'resumed' | 'no_channel';
  primary_thread_id?: number | null;
  last_contact_at?: string | null;
  instagram_account_id?: number | null;
  instagram_deletion_archived_at?: string | null;
}

export interface DealCreatePayload {
  account_id: string;
  title: string;
  budget?: number;
  type?: string;
  brand_name?: string | null;
  pub_date?: string | null;
  terms?: string | null;
  initial_message?: string | null;
}

export interface DealUpdatePayload {
  title?: string;
  stage?: number;
  budget?: number;
  type?: string;
  brand_name?: string | null;
  pub_date?: string | null;
  terms?: string | null;
}

export interface AvailableChannelItem {
  channel_type: string;
  channel_target: string;
  role?: string;
}

export interface CommunicationChannelItem {
  id: string;
  deal_id: number | null;
  author_id: string;
  author_name: string;
  author_handle: string;
  platform: string;
  deal_title: string | null;
  stage: number | null;
  last_message: string;
  last_message_time: string;
  unread_count: number;
  is_archived: boolean;
  channel_target?: string | null;
  available_channels?: AvailableChannelItem[];
  channel_type: 'telegram' | 'email' | 'whatsapp' | 'instagram' | string;
  instagram_login?: string | null;
  instagram_status?: string | null;
  instagram_deleted?: boolean;
  communication_state?: 'active' | 'interrupted' | 'recontact_required' | 'resumed' | 'no_channel' | null;
  primary_thread_id?: number | null;
  channel_identity_id?: number | null;
  can_send?: boolean;
  outreach_status?: 'none' | 'sent' | 'replied';
}

export interface CommunicationAccountAvailability {
  total_accounts: number;
  working_accounts: number;
  has_working_account: boolean;
}

export interface AutoOutreachAccountItem {
  id: number;
  login: string;
  brand_id: number | null;
}

export interface AutoOutreachAuthorItem {
  deal_id: number;
  account_id: number;
  author_name: string;
  author_handle: string;
  already_contacted: boolean;
  eligible: boolean;
  unavailable_reason: string | null;
}

export interface AutoOutreachPreview {
  brand_id: number;
  brand_name: string;
  total_deals: number;
  eligible_count: number;
  already_contacted_count: number;
  unsupported_count: number;
  authors: AutoOutreachAuthorItem[];
  accounts: AutoOutreachAccountItem[];
}

export interface AutoOutreachJob {
  id: number;
  status: 'pending' | 'running' | 'completed' | 'failed' | string;
  position: number;
  total_count: number;
  queued_count: number;
  skipped_count: number;
  failed_count: number;
  error: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface ShortlistBulkMoveResult {
  total: number;
  created_count: number;
  moved_count: number;
  skipped_count: number;
}

export interface AutoOutreachResultItem {
  deal_id: number;
  account_id: number;
  author_handle: string;
  status: 'queued' | 'skipped' | 'failed' | string;
  message_id: number | null;
  sender_account_id: number | null;
  sender_login: string | null;
  error: string | null;
}

export interface AutoOutreachRunResult {
  queued_count: number;
  skipped_count: number;
  failed_count: number;
  results: AutoOutreachResultItem[];
}

export interface DealActivityItem {
  id: number;
  event_type: 'message' | 'stage_changed' | 'channel_blocked' | 'channel_deleted' | 'channel_replaced' | 'communication_resumed' | string;
  description: string | null;
  thread_id: number | null;
  channel_identity_id: number | null;
  message_id: number | null;
  from_stage: number | null;
  to_stage: number | null;
  created_at: string;
}

export interface ChannelIdentityItem {
  id: number;
  sender_account_id: number;
  sender_login: string;
  platform: string;
  status: 'active' | 'blocked' | 'deleted' | 'replaced' | 'pending_verification' | string;
  replaced_by_id: number | null;
  created_at: string;
  updated_at: string;
}

const TOKEN_KEY = 'creatorflow_token';
const USER_KEY = 'creatorflow_user';
const AUTH_COOKIE_NAME = 'cf_auth';
const AUTH_COOKIE_MAX_AGE = 60 * 60 * 24 * 30;

function authCookieDomain(): string {
  const host = window.location.hostname;
  if (/^\d{1,3}(\.\d{1,3}){3}$/.test(host) || !host.includes('.')) return '';
  const parts = host.split('.');
  return '; Domain=.' + parts.slice(-2).join('.');
}

function setAuthCookie(): void {
  const secure = window.location.protocol === 'https:' ? '; Secure' : '';
  document.cookie = `${AUTH_COOKIE_NAME}=1; Path=/; Max-Age=${AUTH_COOKIE_MAX_AGE}; SameSite=Lax${authCookieDomain()}${secure}`;
}

function clearAuthCookie(): void {
  document.cookie = `${AUTH_COOKIE_NAME}=; Path=/; Max-Age=0${authCookieDomain()}`;
}

export interface BrandProduct {
  name: string;
  desc: string;
  tags: string[];
  hue: number;
  product_url: string;
  sku: string;
  logo_url: string;
  gallery: string[];
  selected_image: string;
}

export interface BrandPayType {
  label: string;
  on: boolean;
  rate: string;
  def?: boolean;
  custom?: boolean;
}

export interface BrandRequisites {
  company?: string;
  inn?: string;
  kpp?: string;
  ogrn?: string;
  address?: string;
  contact?: string;
  email?: string;
  phone?: string;
  account?: string;
  bank?: string;
  bik?: string;
  correspondent_account?: string;
}

export interface BrandKb {
  short: string;
  products: BrandProduct[];
  usp: string[];
  allowed: string[];
  forbidden: string[];
  mentions: string[];
  pay_types: BrandPayType[];
  requisites: BrandRequisites;
  logo_url: string;
  product_url: string;
  sku: string;
  gallery: string[];
}

export interface BrandItem {
  id: number;
  name: string;
  category: string;
  status: 'Активен' | 'Черновик' | string;
  hue: number;
  desc: string;
  deals_count: number;
  shortlist_count: number;
  kb: BrandKb;
  created_at: string;
  updated_at: string;
}

export interface BrandPayload {
  name: string;
  category?: string;
  status?: string;
  hue?: number;
  desc?: string;
  kb?: Partial<BrandKb>;
}

export interface EridCheckItem {
  id: number;
  checked_at: string;
  result: string;
  checked_by: string;
}

export interface EridRecord {
  id: number;
  code: string;
  deal_id: number | null;
  deal_title: string | null;
  author_handle: string | null;
  brand_id: number | null;
  brand_name: string | null;
  status: 'Заполняют данные' | 'Активен' | 'Ожидает публикации' | 'Опубликован' | 'Архивирован' | string;
  pub_link: string | null;
  verdict: 'ok' | 'bad' | null;
  created_at: string;
  checks: EridCheckItem[];
}

export interface EridCreatePayload {
  deal_id?: number | null;
  brand_id?: number | null;
  code?: string | null;
}

export interface EridUpdatePayload {
  status?: string;
  pub_link?: string | null;
  verdict?: 'ok' | 'bad' | null;
}

export interface PublicationItem {
  id: number;
  deal_id: number | null;
  author_id: string;
  author_handle: string | null;
  brand_id: number | null;
  brand_name: string | null;
  platform: string;
  type: string;
  text: string;
  published_at: string;
  url: string | null;
  views: number;
  clicks: number;
  revenue: number;
  cost: number;
  erid: string | null;
  sync_status: 'ok' | 'syncing' | 'waiting' | 'error' | string;
}

export interface AnalyticsFunnelStep { stage: number; label: string; count: number }
export interface AnalyticsRevenuePoint { period: string; revenue: number }
export interface AnalyticsTopAuthor { author_id: string; handle: string; revenue: number }
export interface AnalyticsNetwork { platform: string; share: number }

export interface AnalyticsSummary {
  period: string;
  funnel: AnalyticsFunnelStep[];
  revenue: AnalyticsRevenuePoint[];
  top_authors: AnalyticsTopAuthor[];
  networks: AnalyticsNetwork[];
  totals: { revenue: number; deals: number; publications: number; avg_roas: number | null };
}

export interface ShortlistItem {
  account_id: string;
  added_at: string;
  search_query: string | null;
  primary_tone: string | null;
  author: DealAuthorSummary | null;
}

export interface SimilarSearchItem {
  account_id: number;
  platform: string;
  username: string | null;
  title: string;
  url: string | null;
  final_score: number;
  static_avg_er: number | null;
  subscribers_count: number | null;
  country: string | null;
  city: string | null;
  primary_language: string | null;
  primary_tone: string | null;
  match_type: string;
  affinity_reason: string | null;
  description: string | null;
}

export interface SimilarSearchResponse {
  items: SimilarSearchItem[];
  total: number;
  message: string | null;
}

export interface CreatorImportPreviewItem {
  row: number;
  username: string | null;
  platform: string | null;
  status: 'new' | 'exists' | 'skip';
  reason: string | null;
}

export interface CreatorImportPreview {
  items: CreatorImportPreviewItem[];
  total: number;
  new_count: number;
  exists_count: number;
  skip_count: number;
}

export interface CreatorImportResult {
  added_count: number;
  skipped_count: number;
}

const ROOT_API_URL = (import.meta.env.VITE_API_URL || 'https://api.collabrama.ru/api/v1').replace(/\/+$/, '');
const API_BASE = `${ROOT_API_URL.replace(/\/crm\/?$/, '')}/crm`;

export function oauthStartUrl(provider: 'vk' | 'yandex'): string {
  return `${ROOT_API_URL}/crm/auth/oauth/${provider}/start`;
}

export interface OAuthProviders {
  vk: boolean;
  yandex: boolean;
}

// Юридические документы хостятся на основном домене (лендинг/поиск), а не на поддомене CRM.
const LEGAL_HOST = ((import.meta.env.VITE_SEARCH_URL as string | undefined) || 'https://collabrama.ru').replace(/\/+$/, '');

export function legalUrl(page: string): string {
  return `${LEGAL_HOST}/legal/${page}`;
}
export const MEDIA_SERVER_BASE = (() => {
  try {
    const raw = import.meta.env.VITE_API_URL || 'https://api.collabrama.ru/api/v1';
    const fallbackOrigin = typeof window !== 'undefined' ? window.location.origin : 'https://api.collabrama.ru';
    const parsed = new URL(raw, fallbackOrigin);
    return parsed.origin;
  } catch {
    return '';
  }
})();

export function resolveMediaUrl(path?: string | null): string {
  if (!path) return '';
  const trimmed = path.trim();
  if (!trimmed) return '';
  if (trimmed.startsWith('http://') || trimmed.startsWith('https://')) return trimmed;
  const normalizedPath = trimmed.startsWith('/') ? trimmed : `/${trimmed}`;
  if (MEDIA_SERVER_BASE) return `${MEDIA_SERVER_BASE}${normalizedPath}`;
  return normalizedPath;
}

export interface SubscriptionPlanItem {
  id: number;
  name: string;
  price: string | null;
  period_days: number;
  is_active: boolean;
  is_custom: boolean;
  limits: Record<string, number>;
  features: Record<string, boolean>;
}

export interface SubscriptionStatusInfo {
  status: string;
  is_active: boolean;
  plan: SubscriptionPlanItem | null;
  registered_at: string | null;
  started_at: string | null;
  last_payment_at: string | null;
  expires_at: string | null;
  auto_renew: boolean;
  billing_email: string | null;
  trial_used: boolean;
  trial_available: boolean;
}

export interface InstagramAccountItem {
  id: number;
  login: string;
  brand_id: number | null;
  country: string | null;
  status: 'in_queue' | 'needcheck' | 'ok' | 'bad_password' | 'rate_limit_error' | 'not_logged_in' | 'not_logged_in_bad' | 'email_code' | 'error';
  last_error_code: string | null;
  billing: string | null;
  promo: string | null;
  remote_status: string | null;
  action_required: 'password' | 'password_and_two_factor' | 'instagram_notification' | 'two_factor' | 'email_code' | null;
  stuck: boolean;
  created_at: string;
  updated_at: string;
  platform?: string;
  provider?: string;
  rotation_enabled?: boolean;
}

export interface InstagramAccountPayload {
  login: string;
  password: string;
  country?: string;
  two_factor?: string;
  brand_id?: number;
}

export interface InstagramAccountDeleteResult {
  status: string;
  id: number;
  login: string;
  was_last_account: boolean;
}

export interface TelegramAccountItem {
  id: number;
  phone: string;
  login: string;
  username: string | null;
  brand_id: number | null;
  status: 'awaiting_code' | 'awaiting_password' | 'code_request_queued' | 'code_request_in_progress' | 'proxy_error' | 'auth_error' | 'ok' | 'error';
  action_required: 'code' | 'password' | null;
  platform: 'telegram';
  provider: 'telethon';
  rotation_enabled: boolean;
  created_at: string;
  updated_at: string;
  proxy_assigned?: boolean;
  retry_at?: string | null;
}

export interface TelegramAccountPayload {
  phone: string;
  brand_id?: number;
}

export interface TelegramBulkResult {
  accounts: TelegramAccountItem[];
  rejected: { value: string; reason: string }[];
  available_proxies: number;
}

export interface TelegramProxyPool {
  total: number;
  available: number;
  assigned: number;
  disabled: number;
}

export interface TelegramProxyImportResult {
  imported: number;
  duplicates: number;
  rejected: number;
  available: number;
}

export interface TelegramMessageMetrics {
  messages_total: number;
  messages_last_hour: number;
  messages_today: number;
  authors_total: number;
  authors_last_hour: number;
  authors_today: number;
  last_sent_at: string | null;
}

export interface TelegramMonitoringAccount {
  id: number;
  phone: string;
  username: string | null;
  status: string;
  authorized: boolean;
  working: boolean;
  proxy_id: number | null;
  proxy_enabled: boolean;
  last_seen_at: string | null;
  last_error_code: string | null;
  metrics: TelegramMessageMetrics;
}

export interface TelegramMonitoring {
  profile_id: number;
  generated_at: string;
  health_stale_after_seconds: number;
  hour_start: string;
  day_start: string;
  totals: {
    accounts_total: number;
    authorized: number;
    working: number;
    needs_attention: number;
    with_proxy: number;
    messages_total: number;
    messages_last_hour: number;
    messages_today: number;
    authors_total: number;
    authors_last_hour: number;
    authors_today: number;
  };
  proxies: {
    total: number;
    available: number;
    assigned: number;
    assigned_to_profile: number;
    disabled: number;
  };
  accounts: TelegramMonitoringAccount[];
}

export interface TelegramAccountDeleteResult {
  status: string;
  id: number;
  login: string;
  was_last_account: boolean;
}

export type AdminSessionLocation = 'pool' | 'contact' | 'crawler' | 'parser';

export interface AdminTelegramSession {
  id: number;
  alias: string;
  phone_mask: string;
  proxy_display: string | null;
  location: AdminSessionLocation;
  status: 'available' | 'assigned' | 'paused' | 'maintenance' | 'error';
  enabled: boolean;
  health: 'online' | 'offline' | 'unknown' | 'paused' | 'error';
  restart_required: boolean;
  last_heartbeat_at: string | null;
  last_error_code: string | null;
  processed_total: number;
  validations_total: number;
  auth_status: 'queued' | 'in_progress' | 'awaiting_code' | 'awaiting_password' | 'error' | 'ok';
  last_auth_error: string | null;
}

export interface AdminSessionListResponse {
  summary: {
    total: number;
    available: number;
    assigned: number;
    paused: number;
    errors: number;
    online: number;
    restart_required: number;
  };
  sessions: AdminTelegramSession[];
}

export interface AdminSessionMutationResponse {
  session: AdminTelegramSession;
  duplicate: boolean;
}

export interface AdminSessionImportResponse {
  imported: number;
  duplicates: number;
  rejected: number;
  sessions: AdminTelegramSession[];
}

export interface AdminProxyItem {
  id: number;
  display: string;
  enabled: boolean;
  health: 'online' | 'offline' | 'unknown' | 'error' | 'disabled';
  assigned_session_id: number | null;
  assigned_alias: string | null;
  assigned_location: AdminSessionLocation | null;
  last_check_at: string | null;
  last_error_code: string | null;
}

export interface AdminProxyListResponse {
  summary: {
    total: number;
    available: number;
    assigned: number;
    disabled: number;
    online: number;
  };
  proxies: AdminProxyItem[];
}

export interface AdminProxyImportResponse {
  imported: number;
  duplicates: number;
  rejected: number;
  total: number;
  available: number;
}

export interface AdminSessionAssignProxiesResponse {
  sessions: AdminTelegramSession[];
  rejected: { session_id: string; reason: string }[];
}

export interface AdminSessionBulkCreateResponse {
  accounts: AdminTelegramSession[];
  rejected: { value: string; reason: string }[];
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string, readonly field?: string | null) {
    super(message);
    this.name = 'ApiError';
  }
}

async function request<T>(path: string, init: RequestInit = {}, baseUrl: string = API_BASE): Promise<T> {
  const headers: Record<string, string> = { ...(init.headers as Record<string, string> | undefined) };
  if (!(init.body instanceof FormData)) headers['Content-Type'] = 'application/json';
  const token = localStorage.getItem(TOKEN_KEY);
  if (token) headers['Authorization'] = `Bearer ${token}`;
  const response = await fetch(`${baseUrl}${path}`, { ...init, headers });
  if (response.status === 401 && path !== '/auth/login') {
    api.logout();
    window.dispatchEvent(new CustomEvent('creatorflow:auth_expired'));
    throw new ApiError('Сессия истекла. Пожалуйста, войдите снова.', 401);
  }
  if (response.status === 402) {
    window.dispatchEvent(new CustomEvent('creatorflow:subscription_required'));
    throw new ApiError('Подписка не активна', 402);
  }
  if (!response.ok) {
    let detail = `Ошибка запроса (${response.status})`;
    let code: string | undefined;
    let field: string | null | undefined;
    if (response.status === 403) detail = 'Недостаточно прав для этого действия';
    if (response.status >= 500) detail = 'Сервер временно недоступен. Попробуйте позже';
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === 'string' && response.status !== 403 && response.status < 500) detail = body.detail;
      if (typeof body.detail === 'object' && body.detail !== null) {
        const structured = body.detail as { code?: unknown; message?: unknown; field?: unknown };
        if (typeof structured.message === 'string') detail = structured.message;
        if (typeof structured.code === 'string') code = structured.code;
        if (typeof structured.field === 'string' || structured.field === null) field = structured.field;
      }
    } catch {
    }
    throw new ApiError(detail, response.status, code, field);
  }
  return (await response.json()) as T;
}

export interface SupportTicketItem {
  id: number;
  ticket_number: string;
  user_id: number | null;
  email: string;
  category: string;
  subject: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface SupportTicketDetail extends SupportTicketItem {
  description: string;
  page_url: string | null;
  user_agent: string | null;
}

export interface SupportTicketListResponse {
  items: SupportTicketItem[];
  total: number;
  page: number;
  page_size: number;
}

function getStoredUser(): Record<string, unknown> | null {
  const raw = localStorage.getItem(USER_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as Record<string, unknown>;
  } catch {
    return null;
  }
}

export const api = {
  async getPlans(): Promise<SubscriptionPlanItem[]> {
    return request<SubscriptionPlanItem[]>('/billing/plans', {}, ROOT_API_URL);
  },

  async getSubscription(): Promise<SubscriptionStatusInfo> {
    return request<SubscriptionStatusInfo>('/billing/subscription', {}, ROOT_API_URL);
  },

  async getCheckoutUrl(plan: string): Promise<string> {
    const data = await request<{ url: string }>(`/billing/checkout-url?plan=${encodeURIComponent(plan)}`, {}, ROOT_API_URL);
    return data.url;
  },

  async login(email: string, password: string): Promise<LoginResponse> {
    const data = await request<LoginResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    });
    localStorage.setItem(TOKEN_KEY, data.token);
    localStorage.setItem(USER_KEY, JSON.stringify(data.user));
    setAuthCookie();
    return data;
  },

  async forgotPassword(email: string): Promise<void> {
    await request<{ ok: boolean }>('/auth/forgot-password', {
      method: 'POST',
      body: JSON.stringify({ email }),
    });
  },

  async getOAuthProviders(): Promise<OAuthProviders> {
    return request<OAuthProviders>('/auth/oauth/providers');
  },

  async resetPassword(token: string, password: string): Promise<void> {
    await request<{ ok: boolean }>('/auth/reset-password', {
      method: 'POST',
      body: JSON.stringify({ token, password }),
    });
  },

  async register(email: string, password: string, name?: string): Promise<LoginResponse> {
    const data = await request<LoginResponse>('/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, password, name }),
    });
    localStorage.setItem(TOKEN_KEY, data.token);
    localStorage.setItem(USER_KEY, JSON.stringify(data.user));
    setAuthCookie();
    return data;
  },

  async getCreators(): Promise<CreatorRecord[]> {
    const data = await request<CreatorsResponse>('/creators');
    return data.data;
  },

  async getCreatorProfile(creatorId: string): Promise<CreatorProfileDetail> {
    return request<CreatorProfileDetail>(`/creators/${encodeURIComponent(creatorId)}`);
  },

  async addCreatorManual(payload: ManualCreatorPayload): Promise<CreatorRecord> {
    return request<CreatorRecord>('/creators/manual', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async exportToCrmShortlist(accountIds: string[], userEmail: string): Promise<{ added_count: number; redirect_url: string }> {
    return request<{ added_count: number; redirect_url: string }>('/shortlist', {
      method: 'POST',
      body: JSON.stringify({ account_ids: accountIds, user_email: userEmail }),
    });
  },

  async exportShortlist(accountIds: string[]): Promise<{ added_count: number; redirect_url: string }> {
    return request<{ added_count: number; redirect_url: string }>('/shortlist', {
      method: 'POST',
      body: JSON.stringify({ account_ids: accountIds }),
    });
  },

  async updateCreatorStatus(creatorId: string, status: string, archiveActiveDeals?: boolean): Promise<CreatorRecord> {
    return request<CreatorRecord>(`/creators/${encodeURIComponent(creatorId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ status, archive_active_deals: archiveActiveDeals ?? false }),
    });
  },

  async deleteCreator(creatorId: string): Promise<{ status: string; creator_id: string }> {
    return request<{ status: string; creator_id: string }>(`/creators/${encodeURIComponent(creatorId)}`, {
      method: 'DELETE',
    });
  },

  async getDeals(params?: { stage?: number; search?: string }): Promise<DealItem[]> {
    const query = new URLSearchParams();
    if (params?.stage !== undefined) query.set('stage', String(params.stage));
    if (params?.search) query.set('search', params.search);
    const suffix = query.toString() ? `?${query.toString()}` : '';
    return request<DealItem[]>(`/deals${suffix}`);
  },

  async createDeal(payload: DealCreatePayload): Promise<DealItem> {
    return request<DealItem>('/deals', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async moveShortlistToPrimaryContact(brandId?: number): Promise<ShortlistBulkMoveResult> {
    return request<ShortlistBulkMoveResult>('/deals/from-shortlist', {
      method: 'POST',
      body: JSON.stringify({ brand_id: brandId ?? null }),
    });
  },

  async moveVerifiedTelegramToPrimaryContact(brandId?: number): Promise<ShortlistBulkMoveResult> {
    return request<ShortlistBulkMoveResult>('/deals/from-verified-telegram', {
      method: 'POST',
      body: JSON.stringify({ brand_id: brandId ?? null }),
    });
  },

  async movePrimaryContactToShortlist(): Promise<ShortlistBulkMoveResult> {
    return request<ShortlistBulkMoveResult>('/deals/primary-contact/to-shortlist', { method: 'POST' });
  },

  async addVerifiedTelegramToShortlist(): Promise<ShortlistBulkMoveResult> {
    return request<ShortlistBulkMoveResult>('/shortlist/from-verified-telegram', { method: 'POST' });
  },

  async getDeal(dealId: number): Promise<DealItem> {
    return request<DealItem>(`/deals/${dealId}`);
  },

  async repeatDeal(dealId: number): Promise<DealItem> {
    return request<DealItem>(`/deals/${dealId}/repeat`, { method: 'POST' });
  },

  async updateDeal(dealId: number, payload: DealUpdatePayload): Promise<DealItem> {
    return request<DealItem>(`/deals/${dealId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  async replaceDealChannel(dealId: number, senderAccountId?: number): Promise<DealItem> {
    return request<DealItem>(`/deals/${dealId}/replace-channel`, {
      method: 'POST',
      body: JSON.stringify({ sender_account_id: senderAccountId ?? null }),
    });
  },

  async deleteDeal(dealId: number): Promise<{ status: string; deal_id: number }> {
    return request<{ status: string; deal_id: number }>(`/deals/${dealId}`, {
      method: 'DELETE',
    });
  },

  async getDealMessages(dealId: number): Promise<DealMessageItem[]> {
    return request<DealMessageItem[]>(`/deals/${dealId}/messages`);
  },

  async getDealTimeline(dealId: number, params?: { beforeId?: number; limit?: number }): Promise<DealActivityItem[]> {
    const query = new URLSearchParams();
    if (params?.beforeId !== undefined) query.set('before_id', String(params.beforeId));
    if (params?.limit !== undefined) query.set('limit', String(params.limit));
    const suffix = query.toString() ? `?${query.toString()}` : '';
    return request<DealActivityItem[]>(`/deals/${dealId}/timeline${suffix}`);
  },

  async getDealChannels(dealId: number): Promise<ChannelIdentityItem[]> {
    return request<ChannelIdentityItem[]>(`/deals/${dealId}/channels`);
  },

  async sendDealMessage(dealId: number, text?: string | null, senderType: string = 'user', media?: { media_url: string; media_name: string; media_type: string }, preferredChannel?: string): Promise<DealMessageItem> {
    return request<DealMessageItem>(`/deals/${dealId}/messages`, {
      method: 'POST',
      body: JSON.stringify({
        text: text?.trim() || null,
        sender_type: senderType,
        media_url: media?.media_url || null,
        media_name: media?.media_name || null,
        media_type: media?.media_type || null,
        preferred_channel: preferredChannel || null,
      }),
    });
  },

  async getCommunications(): Promise<CommunicationChannelItem[]> {
    return request<CommunicationChannelItem[]>('/communications');
  },

  async getCommunicationAccountAvailability(): Promise<CommunicationAccountAvailability> {
    return request<CommunicationAccountAvailability>('/communications/account-availability');
  },

  async initCommunication(creatorId: string, channelType?: string): Promise<CommunicationChannelItem> {
    const query = `?creator_id=${encodeURIComponent(creatorId)}${channelType ? `&channel_type=${encodeURIComponent(channelType)}` : ''}`;
    return request<CommunicationChannelItem>(`/communications/init${query}`, {
      method: 'POST',
    });
  },

  async previewAutoOutreach(brandId: number): Promise<AutoOutreachPreview> {
    return request<AutoOutreachPreview>(`/outreach/preview?brand_id=${encodeURIComponent(brandId)}`);
  },

  async runAutoOutreach(brandId: number, dealIds: number[]): Promise<AutoOutreachRunResult> {
    return request<AutoOutreachRunResult>('/outreach', {
      method: 'POST',
      body: JSON.stringify({ brand_id: brandId, deal_ids: dealIds, confirmed: true }),
    });
  },

  async startAutoOutreachJob(brandId: number, dealIds: number[]): Promise<AutoOutreachJob> {
    return request<AutoOutreachJob>('/outreach/jobs', {
      method: 'POST',
      body: JSON.stringify({ brand_id: brandId, deal_ids: dealIds, confirmed: true }),
    });
  },

  async getAutoOutreachJob(jobId: number): Promise<AutoOutreachJob> {
    return request<AutoOutreachJob>(`/outreach/jobs/${jobId}`);
  },

  async getCreatorMessages(creatorId: string, channelType?: string): Promise<DealMessageItem[]> {
    const query = channelType ? `?channel_type=${encodeURIComponent(channelType)}` : '';
    return request<DealMessageItem[]>(`/creators/${encodeURIComponent(creatorId)}/messages${query}`);
  },

  async uploadChatFile(file: File): Promise<FileUploadResponse> {
    const form = new FormData();
    form.append('file', file);
    const headers: Record<string, string> = {};
    const token = localStorage.getItem(TOKEN_KEY);
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const response = await fetch(`${API_BASE}/upload`, { method: 'POST', headers, body: form });
    if (response.status === 401) {
      api.logout();
      window.dispatchEvent(new CustomEvent('creatorflow:auth_expired'));
      throw new ApiError('Сессия истекла. Пожалуйста, войдите снова.', 401);
    }
    if (!response.ok) {
      let detail = `Ошибка запроса (${response.status})`;
      try {
        const body = (await response.json()) as { detail?: unknown };
        if (typeof body.detail === 'string') detail = body.detail;
      } catch {
        /* ignore parse failures */
      }
      throw new ApiError(detail, response.status);
    }
    return (await response.json()) as FileUploadResponse;
  },

  async sendCreatorMessage(creatorId: string, text?: string | null, senderType: string = 'user', media?: { media_url: string; media_name: string; media_type: string }, preferredChannel?: string): Promise<DealMessageItem> {
    return request<DealMessageItem>(`/creators/${encodeURIComponent(creatorId)}/messages`, {
      method: 'POST',
      body: JSON.stringify({
        text: text?.trim() || null,
        sender_type: senderType,
        media_url: media?.media_url || null,
        media_name: media?.media_name || null,
        media_type: media?.media_type || null,
        preferred_channel: preferredChannel || null,
      }),
    });
  },

  logout(): void {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    clearAuthCookie();
    window.dispatchEvent(new CustomEvent('creatorflow:logout'));
  },

  isAuthenticated(): boolean {
    const authed = Boolean(localStorage.getItem(TOKEN_KEY));
    if (authed) setAuthCookie();
    return authed;
  },

  saveSession(token: string, user: Record<string, unknown>): void {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(USER_KEY, JSON.stringify(user));
    setAuthCookie();
  },

  updateUser(user: Record<string, unknown>): void {
    localStorage.setItem(USER_KEY, JSON.stringify(user));
  },

  async getMe(): Promise<Record<string, unknown>> {
    return request<Record<string, unknown>>('/auth/me');
  },

  async updateMe(instagramUsername: string): Promise<Record<string, unknown>> {
    return request<Record<string, unknown>>('/auth/me', {
      method: 'PATCH',
      body: JSON.stringify({ instagram_username: instagramUsername }),
    });
  },

  async updateProfile(payload: { name: string; full_name: string; phone: string }): Promise<Record<string, unknown>> {
    return request<Record<string, unknown>>('/auth/me', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    });
  },

  async getInstagramAccounts(brandId?: number): Promise<InstagramAccountItem[]> {
    return request<InstagramAccountItem[]>(brandId ? `/brands/${brandId}/accounts` : '/instagram-accounts');
  },

  async addInstagramAccount(payload: InstagramAccountPayload, brandId?: number): Promise<InstagramAccountItem> {
    const path = brandId ? `/brands/${brandId}/accounts` : '/instagram-accounts';
    return request<InstagramAccountItem>(path, { method: 'POST', body: JSON.stringify(payload) });
  },

  async confirmInstagramAccount(accountId: number, payload: { password?: string; two_factor?: string }, brandId?: number): Promise<InstagramAccountItem> {
    const path = brandId ? `/brands/${brandId}/accounts/${accountId}/confirm` : `/instagram-accounts/${accountId}/confirm`;
    return request<InstagramAccountItem>(path, { method: 'POST', body: JSON.stringify(payload) });
  },

  async resumeInstagramAccount(accountId: number, brandId?: number): Promise<InstagramAccountItem> {
    const path = brandId ? `/brands/${brandId}/accounts/${accountId}/resume` : `/instagram-accounts/${accountId}/resume`;
    return request<InstagramAccountItem>(path, { method: 'POST', body: '{}' });
  },

  async resetInstagramAccount(accountId: number, brandId?: number): Promise<InstagramAccountItem> {
    const path = brandId ? `/brands/${brandId}/accounts/${accountId}/reset` : `/instagram-accounts/${accountId}/reset`;
    return request<InstagramAccountItem>(path, { method: 'POST', body: '{}' });
  },

  async deleteInstagramAccount(accountId: number, brandId?: number): Promise<InstagramAccountDeleteResult> {
    const path = brandId ? `/brands/${brandId}/accounts/${accountId}` : `/instagram-accounts/${accountId}`;
    return request<InstagramAccountDeleteResult>(path, { method: 'DELETE' });
  },

  async getTelegramAccounts(): Promise<TelegramAccountItem[]> {
    return request<TelegramAccountItem[]>('/telegram-accounts');
  },

  async addTelegramAccount(payload: TelegramAccountPayload): Promise<TelegramAccountItem> {
    return request<TelegramAccountItem>('/telegram-accounts', { method: 'POST', body: JSON.stringify(payload) });
  },

  async confirmTelegramAccount(accountId: number, payload: { code?: string; password?: string }): Promise<TelegramAccountItem> {
    return request<TelegramAccountItem>(`/telegram-accounts/${accountId}/confirm`, { method: 'POST', body: JSON.stringify(payload) });
  },

  async bulkAddTelegramAccounts(payload: { content: string; brand_id?: number }): Promise<TelegramBulkResult> {
    return request<TelegramBulkResult>('/telegram-accounts/bulk', { method: 'POST', body: JSON.stringify(payload) });
  },

  async getTelegramMonitoring(): Promise<TelegramMonitoring> {
    return request<TelegramMonitoring>('/telegram-accounts/monitoring');
  },

  async getTelegramProxyPool(): Promise<TelegramProxyPool> {
    return request<TelegramProxyPool>('/telegram-accounts/proxy-pool');
  },

  async importTelegramProxies(content: string): Promise<TelegramProxyImportResult> {
    return request<TelegramProxyImportResult>('/telegram-accounts/proxy-pool/import', { method: 'POST', body: JSON.stringify({ content }) });
  },

  async deleteTelegramAccount(accountId: number): Promise<TelegramAccountDeleteResult> {
    return request<TelegramAccountDeleteResult>(`/telegram-accounts/${accountId}`, { method: 'DELETE' });
  },

  async getAdminTelegramSessions(): Promise<AdminSessionListResponse> {
    return request<AdminSessionListResponse>('/admin/telegram-sessions', {}, ROOT_API_URL);
  },

  async registerAdminTelegramSessions(): Promise<AdminSessionImportResponse> {
    return request<AdminSessionImportResponse>('/admin/telegram-sessions/register-existing', { method: 'POST', body: '{}' }, ROOT_API_URL);
  },

  async uploadAdminTelegramSession(payload: {
    alias: string;
    phone: string;
    location: AdminSessionLocation;
    proxy_url: string;
    session_file: File;
    config_file: File;
  }): Promise<AdminSessionMutationResponse> {
    const body = new FormData();
    body.set('alias', payload.alias);
    body.set('phone', payload.phone);
    body.set('location', payload.location);
    body.set('proxy_url', payload.proxy_url);
    body.set('session_file', payload.session_file);
    body.set('config_file', payload.config_file);
    return request<AdminSessionMutationResponse>('/admin/telegram-sessions/upload', {
      method: 'POST',
      body,
      headers: { 'Idempotency-Key': crypto.randomUUID() },
    }, ROOT_API_URL);
  },

  async moveAdminTelegramSession(sessionId: number, destination: AdminSessionLocation): Promise<AdminSessionMutationResponse> {
    return request<AdminSessionMutationResponse>(`/admin/telegram-sessions/${sessionId}/move`, {
      method: 'POST',
      body: JSON.stringify({ destination }),
      headers: { 'Idempotency-Key': crypto.randomUUID() },
    }, ROOT_API_URL);
  },

  async setAdminTelegramSessionEnabled(sessionId: number, enabled: boolean): Promise<AdminSessionMutationResponse> {
    return request<AdminSessionMutationResponse>(`/admin/telegram-sessions/${sessionId}/enabled`, {
      method: 'POST',
      body: JSON.stringify({ enabled }),
      headers: { 'Idempotency-Key': crypto.randomUUID() },
    }, ROOT_API_URL);
  },

  async getAdminTelegramProxies(): Promise<AdminProxyListResponse> {
    return request<AdminProxyListResponse>('/admin/telegram-proxies', {}, ROOT_API_URL);
  },

  async importAdminTelegramProxies(content: string): Promise<AdminProxyImportResponse> {
    return request<AdminProxyImportResponse>('/admin/telegram-proxies/import', {
      method: 'POST',
      body: JSON.stringify({ content }),
    }, ROOT_API_URL);
  },

  async assignAdminTelegramProxies(sessionIds: number[]): Promise<AdminSessionAssignProxiesResponse> {
    return request<AdminSessionAssignProxiesResponse>('/admin/telegram-sessions/assign-proxies', {
      method: 'POST',
      body: JSON.stringify({ session_ids: sessionIds }),
    }, ROOT_API_URL);
  },

  async bulkCreateAdminTelegramSessions(phones: string, location: AdminSessionLocation, concurrency = 4): Promise<AdminSessionBulkCreateResponse> {
    return request<AdminSessionBulkCreateResponse>('/admin/telegram-sessions/bulk', {
      method: 'POST',
      body: JSON.stringify({ phones, location, concurrency }),
    }, ROOT_API_URL);
  },

  async confirmAdminTelegramSession(sessionId: number, payload: { code?: string; password?: string }): Promise<AdminSessionMutationResponse> {
    return request<AdminSessionMutationResponse>(`/admin/telegram-sessions/${sessionId}/confirm`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }, ROOT_API_URL);
  },

  async requestNewAdminTelegramSessionCode(sessionId: number): Promise<AdminTelegramSession> {
    return request<AdminTelegramSession>(`/admin/telegram-sessions/${sessionId}/request-code`, { method: 'POST', body: '{}' }, ROOT_API_URL);
  },

  getCurrentUser(): Record<string, unknown> | null {
    return getStoredUser();
  },

  getToken(): string {
    return localStorage.getItem(TOKEN_KEY) ?? '';
  },

  async getMyTickets(): Promise<SupportTicketItem[]> {
    return request<SupportTicketItem[]>('/support/my-tickets', {}, ROOT_API_URL);
  },

  async getMyTicket(ticketId: number): Promise<SupportTicketDetail> {
    return request<SupportTicketDetail>(`/support/my-tickets/${ticketId}`, {}, ROOT_API_URL);
  },

  async createTicket(payload: { category: string; subject: string; description: string }): Promise<SupportTicketItem> {
    return request<SupportTicketItem>('/support/tickets', {
      method: 'POST',
      body: JSON.stringify({
        ...payload,
        page_url: window.location.href,
        user_agent: window.navigator.userAgent,
      }),
    }, ROOT_API_URL);
  },

  async cancelSubscription(password: string): Promise<{ ok: boolean; expires_at: string | null }> {
    return request<{ ok: boolean; expires_at: string | null }>('/billing/cancel-subscription', {
      method: 'POST',
      body: JSON.stringify({ password }),
    }, ROOT_API_URL);
  },

  async activateTrial(): Promise<{ ok: boolean; expires_at: string; period_days: number }> {
    return request<{ ok: boolean; expires_at: string; period_days: number }>('/billing/trial/activate', {
      method: 'POST',
      body: '{}',
    }, ROOT_API_URL);
  },

  async getTickets(params: { status?: string; category?: string; page?: number; pageSize?: number } = {}): Promise<SupportTicketListResponse> {
    const query = new URLSearchParams();
    if (params.status) query.set('status', params.status);
    if (params.category) query.set('category', params.category);
    query.set('page', String(params.page ?? 1));
    query.set('page_size', String(params.pageSize ?? 20));
    return request<SupportTicketListResponse>(`/support/tickets?${query.toString()}`, {}, ROOT_API_URL);
  },

  async getTicket(ticketId: number): Promise<SupportTicketDetail> {
    return request<SupportTicketDetail>(`/support/tickets/${ticketId}`, {}, ROOT_API_URL);
  },

  async updateTicketStatus(ticketId: number, status: string): Promise<SupportTicketItem> {
    return request<SupportTicketItem>(`/support/tickets/${ticketId}`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    }, ROOT_API_URL);
  },

  async bulkTickets(ticketIds: number[], action: 'delete' | 'set_status', status?: string): Promise<number> {
    const data = await request<{ affected: number }>('/support/tickets/bulk', {
      method: 'POST',
      body: JSON.stringify({ ticket_ids: ticketIds, action, status }),
    }, ROOT_API_URL);
    return data.affected;
  },

  async deleteTicket(ticketId: number): Promise<void> {
    const headers: Record<string, string> = {};
    const token = localStorage.getItem(TOKEN_KEY);
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const response = await fetch(`${ROOT_API_URL}/support/tickets/${ticketId}`, { method: 'DELETE', headers });
    if (response.status === 401) {
      api.logout();
      window.dispatchEvent(new CustomEvent('creatorflow:auth_expired'));
      throw new ApiError('Сессия истекла. Пожалуйста, войдите снова.', 401);
    }
    if (!response.ok) {
      let detail = `Ошибка запроса (${response.status})`;
      try {
        const body = (await response.json()) as { detail?: unknown };
        if (typeof body.detail === 'string') detail = body.detail;
      } catch {
        /* ignore parse failures */
      }
      throw new ApiError(detail, response.status);
    }
  },

  async getBrands(): Promise<BrandItem[]> {
    return request<BrandItem[]>('/brands');
  },

  async getBrand(brandId: number): Promise<BrandItem> {
    return request<BrandItem>(`/brands/${brandId}`);
  },

  async createBrand(payload: BrandPayload): Promise<BrandItem> {
    return request<BrandItem>('/brands', { method: 'POST', body: JSON.stringify(payload) });
  },

  async updateBrand(brandId: number, payload: BrandPayload): Promise<BrandItem> {
    return request<BrandItem>(`/brands/${brandId}`, { method: 'PATCH', body: JSON.stringify(payload) });
  },

  async deleteBrand(brandId: number): Promise<{ status: string; brand_id: number }> {
    return request<{ status: string; brand_id: number }>(`/brands/${brandId}`, { method: 'DELETE' });
  },

  async getEridRecords(params: { brandId?: number; status?: string } = {}): Promise<EridRecord[]> {
    const query = new URLSearchParams();
    if (params.brandId !== undefined) query.set('brand_id', String(params.brandId));
    if (params.status) query.set('status', params.status);
    const suffix = query.toString() ? `?${query.toString()}` : '';
    return request<EridRecord[]>(`/erid${suffix}`);
  },

  async createEridRecord(payload: EridCreatePayload): Promise<EridRecord> {
    return request<EridRecord>('/erid', { method: 'POST', body: JSON.stringify(payload) });
  },

  async updateEridRecord(recordId: number, payload: EridUpdatePayload): Promise<EridRecord> {
    return request<EridRecord>(`/erid/${recordId}`, { method: 'PATCH', body: JSON.stringify(payload) });
  },

  async addEridCheck(recordId: number, result: string): Promise<EridRecord> {
    return request<EridRecord>(`/erid/${recordId}/checks`, { method: 'POST', body: JSON.stringify({ result }) });
  },

  async getPublications(params: { brandId?: number } = {}): Promise<PublicationItem[]> {
    const query = new URLSearchParams();
    if (params.brandId !== undefined) query.set('brand_id', String(params.brandId));
    const suffix = query.toString() ? `?${query.toString()}` : '';
    return request<PublicationItem[]>(`/publications${suffix}`);
  },

  async getAnalyticsSummary(params: { period?: string; brandId?: number } = {}): Promise<AnalyticsSummary> {
    const query = new URLSearchParams();
    if (params.period) query.set('period', params.period);
    if (params.brandId !== undefined) query.set('brand_id', String(params.brandId));
    const suffix = query.toString() ? `?${query.toString()}` : '';
    return request<AnalyticsSummary>(`/analytics/summary${suffix}`);
  },

  async getShortlist(): Promise<ShortlistItem[]> {
    return request<ShortlistItem[]>('/shortlist');
  },

  async setShortlistSelection(accountId: string, isShortlisted: boolean): Promise<{ status: string; account_id: string; is_shortlisted: boolean }> {
    return request<{ status: string; account_id: string; is_shortlisted: boolean }>(`/shortlist/${encodeURIComponent(accountId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ is_shortlisted: isShortlisted }),
    });
  },

  async removeFromShortlist(accountId: string): Promise<{ status: string; account_id: string }> {
    return request<{ status: string; account_id: string }>(`/shortlist/${encodeURIComponent(accountId)}`, { method: 'DELETE' });
  },

  async findSimilarAuthors(accountIds: string[]): Promise<SimilarSearchResponse> {
    return request<SimilarSearchResponse>('/search/similar', {
      method: 'POST',
      body: JSON.stringify({ account_ids: accountIds }),
    }, ROOT_API_URL);
  },

  async previewCreatorsImport(file: File): Promise<CreatorImportPreview> {
    const form = new FormData();
    form.append('file', file);
    const headers: Record<string, string> = {};
    const token = localStorage.getItem(TOKEN_KEY);
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const response = await fetch(`${API_BASE}/creators/import/preview`, { method: 'POST', headers, body: form });
    if (response.status === 401) {
      api.logout();
      window.dispatchEvent(new CustomEvent('creatorflow:auth_expired'));
      throw new ApiError('Сессия истекла. Пожалуйста, войдите снова.', 401);
    }
    if (!response.ok) {
      let detail = `Ошибка запроса (${response.status})`;
      try {
        const body = (await response.json()) as { detail?: unknown };
        if (typeof body.detail === 'string') detail = body.detail;
      } catch {
        /* ignore parse failures */
      }
      throw new ApiError(detail, response.status);
    }
    return (await response.json()) as CreatorImportPreview;
  },

  async commitCreatorsImport(items: { username: string; platform: string }[]): Promise<CreatorImportResult> {
    return request<CreatorImportResult>('/creators/import/commit', {
      method: 'POST',
      body: JSON.stringify({ items }),
    });
  },
};

export function mapDealItemToDeal(item: DealItem): Deal {
  const authorTitle = item.author ? (item.author.username || item.author.title) : '';
  return {
    id: String(item.id),
    title: item.title || authorTitle,
    brandId: item.brand_name ? String(item.brand_name) : 'b1',
    authorId: String(item.account_id),
    authorSummary: item.author,
    parentDealId: item.parent_deal_id ? String(item.parent_deal_id) : null,
    budget: item.budget,
    stage: item.stage,
    date: new Date(item.created_at).toLocaleDateString('ru-RU'),
    pubDate: item.pub_date || '',
    type: item.type as Deal['type'],
    msgs: item.last_message ? [{ id: String(item.last_message.id), from: item.last_message.sender_type === 'creator' ? 'author' : 'user', text: item.last_message.text || '', time: new Date(item.last_message.created_at).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' }) }] : [],
    desc: item.terms || '',
    terms: item.terms || '',
    exclusive: false,
    edits: 2,
    erid: item.erid ?? undefined,
  };
}

export function userName(user: Record<string, unknown> | null): string {
  if (!user) return '';
  const email = typeof user.email === 'string' ? user.email : '';
  const name = typeof user.name === 'string' && user.name ? user.name : '';
  return name || email;
}

export function userHandle(user: Record<string, unknown> | null): string {
  const email = typeof user?.email === 'string' && user.email ? user.email : '';
  return email ? '@' + email.split('@')[0] : '';
}

export const STATUS_OPTIONS: string[] = ['Свободен', 'В сделке', 'В архиве'];

export function normalizeSocial(raw: string | null | undefined): Social {
  const value = (raw ?? '').trim();
  const lower = value.toLowerCase();
  if (lower === 'instagram') return 'Instagram';
  if (lower === 'youtube') return 'YouTube';
  if (lower === 'telegram') return 'Telegram';
  if (lower === 'tiktok') return 'TikTok';
  if (lower === 'vk' || lower === 'вконтакте') return 'VK';
  return 'Дзен';
}

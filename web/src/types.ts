export interface UserInfo {
  id: number;
  username: string;
  role: string;
}

export interface LoginResponse {
  token: string;
  expiresAt: string;
  user: UserInfo;
}

export interface MagnetItem {
  id: number;
  movieId: number;
  infoHash: string;
  magnetUri: string;
  fileName: string;
  sizeText: string;
  sizeBytes: number;
  pushedCount: number;
  lastPushedAt: string | null;
  isRecommended?: boolean;
}

export interface MovieSummary {
  id: number;
  sourceId: string;
  externalId: string;
  title: string;
  code: string;
  releaseDate: string;
  duration: string;
  studio: string;
  rating: string;
  ratingScore: number;
  actors: string[];
  detailUrl: string;
  coverUrl: string;
  hasLocalCover: boolean;
  hasLocalDetail: boolean;
  hasMagnet: boolean;
  bestMagnetId: number | null;
  isViewed: boolean;
  viewedAt: string | null;
  tags: string[];
  downloadStatus: string;
  magnetCount: number;
  createdAt: string;
  updatedAt: string;
}

export interface MovieDetail extends MovieSummary {
  detailLocalPath: string;
  coverLocalPath: string;
  magnets: MagnetItem[];
}

export interface MovieListResponse {
  items: MovieSummary[];
  total: number;
  page: number;
  size: number;
}

export interface DownloadTask {
  id: string;
  movieId: number;
  movieTitle: string;
  magnetId: number;
  infoHash: string;
  magnetUri: string;
  downloaderId: string;
  externalTaskId: string;
  status: string;
  message: string;
  createdAt: string;
  updatedAt: string;
}

export interface DownloadHistoryResponse {
  items: DownloadTask[];
  total: number;
  page: number;
  size: number;
}

export interface PluginSchemaField {
  key: string;
  label: string;
  type: "text" | "password" | "number" | "boolean";
  placeholder?: string;
  helpText?: string;
}

export interface PluginItem {
  kind: "scraper" | "downloader";
  id: string;
  manifest: {
    id: string;
    name: string;
    version: string;
    domains?: string[];
    requiresProxy?: boolean;
    requiresCfBypass?: boolean;
    configSchema?: PluginSchemaField[];
  };
  enabled: boolean;
  config: Record<string, unknown>;
}

export interface NetworkSettings {
  proxyUrl: string;
  proxyUrlConfigured?: boolean;
  timeoutMs: number;
  cfBypass: {
    enabled: boolean;
    solverUrl: string;
    solverUrlConfigured?: boolean;
    cookies: Record<string, string>;
    cookiesConfigured?: boolean;
    userAgent: string;
    retries: number;
  };
  siteProxies: Record<string, string>;
  defaultDownloaderId: string;
  defaultSavePath: string;
  autoScrapeEnabled: boolean;
  autoScrapeTime: string;
  autoScrapeSourceId: string;
  autoScrapePages: number;
  lastAutoScrapeAt: string;
  lastAutoScrapeMessage: string;
}

export interface NetworkTestResult {
  ok: boolean;
  latencyMs: number;
  message: string;
  statusCode?: number;
  version?: string;
}

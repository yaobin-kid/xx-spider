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
}

export interface MovieSummary {
  id: number;
  sourceId: string;
  externalId: string;
  title: string;
  detailUrl: string;
  coverUrl: string;
  hasLocalCover: boolean;
  hasLocalDetail: boolean;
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
}

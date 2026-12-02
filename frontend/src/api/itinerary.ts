/**
 * 行程相关 API 封装（M3：读取 / 编辑 / 重算 / POI 搜索 / 配置；M4：分享、静态地图）。
 * 服务端是唯一事实源：编辑接口返回全量行程，前端整树替换。
 */
import client from './client'
import type {
  CollabInviteInfo,
  CollabInviteResponse,
  CollabJoinResponse,
  CollaboratorListResponse,
  ConfigResponse,
  EditOperation,
  Itinerary,
  ItinerarySummary,
  PoiSearchResponse,
  RecalculateRequest,
  ShareResponse,
  TicketPriceResponse,
} from '@/types/models'

export async function fetchItinerary(id: string): Promise<Itinerary> {
  const { data } = await client.get<Itinerary>(`/itineraries/${id}`)
  return data
}

export async function patchItinerary(
  id: string,
  version: number,
  operations: EditOperation[],
): Promise<Itinerary> {
  const { data } = await client.patch<Itinerary>(`/itineraries/${id}`, { version, operations })
  return data
}

export async function recalculateItinerary(
  id: string,
  payload: RecalculateRequest = {},
): Promise<Itinerary> {
  const { data } = await client.post<Itinerary>(`/itineraries/${id}/recalculate`, payload)
  return data
}

export async function searchPois(params: {
  city: string
  keywords?: string
  types?: string
  page_size?: number
}): Promise<PoiSearchResponse> {
  const { data } = await client.get<PoiSearchResponse>('/pois/search', { params })
  return data
}

export async function fetchConfig(): Promise<ConfigResponse> {
  const { data } = await client.get<ConfigResponse>('/config')
  return data
}

/** 导出稿底图：后端代理高德静态图，无 Key 时返回 SVG 兜底。 */
export function staticMapUrl(
  id: string,
  params: { w?: number; h?: number; version?: number } = {},
): string {
  const search = new URLSearchParams()
  search.set('w', String(params.w ?? 750))
  search.set('h', String(params.h ?? 420))
  // 版本参与 URL：编辑后自动换图，同时让浏览器缓存命中旧版本
  if (params.version !== undefined) search.set('v', String(params.version))
  return `/api/v1/itineraries/${id}/static-map?${search.toString()}`
}

export async function createShare(id: string): Promise<ShareResponse> {
  const { data } = await client.post<ShareResponse>(`/itineraries/${id}/share`)
  return data
}

export async function fetchSharedItinerary(shareId: string): Promise<Itinerary> {
  const { data } = await client.get<Itinerary>(`/shares/${shareId}`)
  return data
}

// --- M5 归属 / 历史 / 收藏 ---

export async function fetchHistory(): Promise<ItinerarySummary[]> {
  const { data } = await client.get<ItinerarySummary[]>('/itineraries')
  return data
}

export async function setFavorite(id: string, favorite: boolean): Promise<Itinerary> {
  const { data } = await client.patch<Itinerary>(`/itineraries/${id}/favorite`, { favorite })
  return data
}

// --- v2 门票参考价 ---

export async function fetchTicketPrices(
  id: string,
  refresh = false,
): Promise<TicketPriceResponse> {
  const { data } = await client.get<TicketPriceResponse>(`/itineraries/${id}/ticket-prices`, {
    params: refresh ? { refresh: 'true' } : {},
  })
  return data
}

// --- v2 多人协作 ---

export async function createCollabInvite(id: string): Promise<CollabInviteResponse> {
  const { data } = await client.post<CollabInviteResponse>(`/itineraries/${id}/collab-invite`)
  return data
}

export async function fetchCollabInvite(token: string): Promise<CollabInviteInfo> {
  const { data } = await client.get<CollabInviteInfo>(`/collab/${token}`)
  return data
}

export async function joinCollab(token: string): Promise<CollabJoinResponse> {
  const { data } = await client.post<CollabJoinResponse>(`/collab/${token}/join`)
  return data
}

export async function fetchCollaborators(id: string): Promise<CollaboratorListResponse> {
  const { data } = await client.get<CollaboratorListResponse>(`/itineraries/${id}/collaborators`)
  return data
}

export async function leaveCollab(id: string): Promise<void> {
  await client.delete(`/itineraries/${id}/collaborators/me`)
}

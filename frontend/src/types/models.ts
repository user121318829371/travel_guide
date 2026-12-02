/**
 * 应用层类型别名：从自动生成的 OpenAPI 类型派生，避免手写类型与后端漂移。
 * 修改后端 schemas 后执行 `python scripts/export_openapi.py && npm run gen-types`。
 *
 * 注意：Pydantic 会为同一模型生成 Input / Output 两个变体（默认值导致 required 差异），
 * 请求用 Input，读取行程快照用 Output。
 */
import type { components } from './api'

export type HealthResponse = components['schemas']['HealthResponse']

export type TravelRequest = components['schemas']['TravelRequest-Input']
export type TravelRequestSnapshot = components['schemas']['TravelRequest-Output']

export type TaskAccepted = components['schemas']['TaskAccepted']
export type Itinerary = components['schemas']['Itinerary']
export type DayPlan = components['schemas']['DayPlan']
export type ItineraryItem = components['schemas']['ItineraryItem']
export type BudgetBreakdown = components['schemas']['BudgetBreakdown']
export type POI = components['schemas']['POI']
export type RouteLeg = components['schemas']['RouteLeg']

// --- M3 编辑 / 搜索 / 配置 ---
export type AddOp = components['schemas']['AddOp']
export type RemoveOp = components['schemas']['RemoveOp']
export type MoveOp = components['schemas']['MoveOp']
export type UpdateOp = components['schemas']['UpdateOp']
export type EditOperation = AddOp | RemoveOp | MoveOp | UpdateOp
export type ItineraryPatch = components['schemas']['ItineraryPatch']
export type RecalculateRequest = components['schemas']['RecalculateRequest']
export type PoiSearchResponse = components['schemas']['PoiSearchResponse']
export type ConfigResponse = components['schemas']['ConfigResponse']

// --- M4 分享 ---
export type ShareResponse = components['schemas']['ShareResponse']

// --- M5 归属 / 历史 / 收藏 ---
export type ItinerarySummary = components['schemas']['ItinerarySummary']

// --- v2 门票参考价 ---
export type TicketPriceSnapshot = components['schemas']['TicketPriceSnapshot']
export type TicketPriceResponse = components['schemas']['TicketPriceResponse']

// --- v2 多人协作 ---
// Literal 别名不会生成独立 schema 组件，这里与后端 CollabRole 保持一致
export type CollabRole = 'owner' | 'editor'
export type CollabInviteResponse = components['schemas']['CollabInviteResponse']
export type CollabInviteInfo = components['schemas']['CollabInviteInfo']
export type CollabJoinResponse = components['schemas']['CollabJoinResponse']
export type CollaboratorEntry = components['schemas']['CollaboratorEntry']
export type CollaboratorListResponse = components['schemas']['CollaboratorListResponse']

/**
 * 前端导出（开发文档 10.2）。
 *
 * - PNG：按 block 分块截图（规避 Safari Canvas 高度上限），超过 8000px 自动分张；
 * - PDF：A4 纵向，图片贴入（不使用 PDF 内置字体，彻底规避中文乱码），
 *   分页时按 block 高度自动换页，页脚为 ASCII（页码 + 生成时间）。
 */
import html2canvas from 'html2canvas'
import { jsPDF } from 'jspdf'
import type { Ref } from 'vue'
import { ref } from 'vue'

import i18n from '@/i18n'

export interface ExportSheetHandle {
  getBlocks: () => HTMLElement[]
  whenReady: () => Promise<void>
}

export interface ExportInfo {
  destination: string
  startDate: string
  endDate: string
}

const CAPTURE_SCALE = 2
const PNG_MAX_PART_HEIGHT = 8000
const BLOCK_GAP = 24

async function captureBlock(block: HTMLElement): Promise<HTMLCanvasElement> {
  return Promise.race([
    html2canvas(block, {
      scale: CAPTURE_SCALE,
      useCORS: true,
      backgroundColor: '#ffffff',
      logging: false,
      imageTimeout: 3000,
    }),
    new Promise<never>((_, reject) => {
      setTimeout(() => reject(new Error(i18n.global.t('export.errorTimeout'))), 15_000)
    }),
  ])
}

function composePart(canvases: HTMLCanvasElement[]): HTMLCanvasElement {
  const width = Math.max(...canvases.map((canvas) => canvas.width))
  const height =
    canvases.reduce((sum, canvas) => sum + canvas.height, 0) + BLOCK_GAP * (canvases.length - 1)
  const output = document.createElement('canvas')
  output.width = width
  output.height = height
  const ctx = output.getContext('2d')
  if (!ctx) throw new Error(i18n.global.t('export.errorNoCanvas'))
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, width, height)
  let y = 0
  for (const canvas of canvases) {
    ctx.drawImage(canvas, 0, y)
    y += canvas.height + BLOCK_GAP
  }
  return output
}

function canvasToBlob(canvas: HTMLCanvasElement): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (blob) resolve(blob)
      else reject(new Error(i18n.global.t('export.errorPngEncode')))
    }, 'image/png')
  })
}

function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}

function safeName(info: ExportInfo, extension: string): string {
  const raw = `${info.destination}${info.startDate}-${info.endDate}${i18n.global.t('export.fileSuffix')}`
  return `${raw.replace(/[\\/:*?"<>|]/g, '_')}.${extension}`
}

export function useExport(sheetRef: Ref<ExportSheetHandle | null>) {
  const exporting = ref<'png' | 'pdf' | null>(null)

  async function prepare(): Promise<HTMLElement[]> {
    const sheet = sheetRef.value
    if (!sheet) throw new Error(i18n.global.t('export.errorNotReady'))
    await sheet.whenReady()
    const blocks = sheet.getBlocks()
    if (!blocks.length) throw new Error(i18n.global.t('export.errorEmpty'))
    return blocks
  }

  async function exportPng(info: ExportInfo): Promise<number> {
    if (exporting.value) return 0
    exporting.value = 'png'
    try {
      const blocks = await prepare()
      const parts: HTMLCanvasElement[][] = []
      let current: HTMLCanvasElement[] = []
      let currentHeight = 0

      for (const block of blocks) {
        const canvas = await captureBlock(block)
        if (current.length && currentHeight + canvas.height + BLOCK_GAP > PNG_MAX_PART_HEIGHT) {
          parts.push(current)
          current = []
          currentHeight = 0
        }
        current.push(canvas)
        currentHeight += canvas.height + BLOCK_GAP
      }
      if (current.length) parts.push(current)

      const base = safeName(info, 'png').replace(/\.png$/, '')
      for (const [index, group] of parts.entries()) {
        const blob = await canvasToBlob(composePart(group))
        const suffix = parts.length > 1 ? `-${index + 1}` : ''
        downloadBlob(blob, `${base}${suffix}.png`)
      }
      return parts.length
    } finally {
      exporting.value = null
    }
  }

  async function exportPdf(info: ExportInfo): Promise<void> {
    if (exporting.value) return
    exporting.value = 'pdf'
    try {
      const blocks = await prepare()
      const doc = new jsPDF({ unit: 'mm', format: 'a4', orientation: 'portrait' })
      const pageWidth = 210
      const pageHeight = 297
      const margin = 12
      const contentWidth = pageWidth - margin * 2
      const footerReserve = 10
      const contentHeight = pageHeight - margin * 2 - footerReserve

      let pageNo = 1
      const stamp = new Intl.DateTimeFormat('en-CA', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
      }).format(new Date())

      const closePage = () => {
        doc.setFontSize(8)
        doc.setTextColor(148, 163, 184)
        doc.text(
          `Travel Guide · ${info.startDate} to ${info.endDate} · Page ${pageNo}`,
          margin,
          pageHeight - 6,
        )
        doc.text(`Generated ${stamp}`, pageWidth - margin, pageHeight - 6, { align: 'right' })
      }

      let y = margin
      for (const block of blocks) {
        const canvas = await captureBlock(block)
        let width = contentWidth
        let height = (canvas.height * contentWidth) / canvas.width
        if (height > contentHeight) {
          width = (width * contentHeight) / height
          height = contentHeight
        }

        if (y > margin && y + height > margin + contentHeight) {
          closePage()
          doc.addPage()
          pageNo += 1
          y = margin
        }

        const x = margin + (contentWidth - width) / 2
        doc.addImage(
          canvas.toDataURL('image/jpeg', 0.92),
          'JPEG',
          x,
          y,
          width,
          height,
          undefined,
          'FAST',
        )
        y += height + 4
      }

      closePage()
      doc.save(safeName(info, 'pdf'))
    } finally {
      exporting.value = null
    }
  }

  return { exporting, exportPng, exportPdf }
}

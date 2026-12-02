import type { Table, TableRelationship } from './table'

export interface DesignerNodeData {
  table: Table
  isSelected?: boolean
}

export interface DesignerEdgeData {
  relationship: TableRelationship
}

export interface CanvasPosition {
  x: number
  y: number
}

export interface TableNodeLayout {
  table_id: string
  position: CanvasPosition
}

export interface DesignerState {
  nodeLayouts: Record<string, CanvasPosition>
}

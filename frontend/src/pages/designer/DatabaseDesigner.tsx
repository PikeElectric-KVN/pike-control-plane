import { useCallback, useEffect, useRef, useState } from 'react'
import { useTheme } from 'next-themes'
import { isLightTheme } from '@/lib/themes'
import { useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  MiniMap,
  useNodesState,
  useEdgesState,
  useReactFlow,
  Handle,
  Position,
  ConnectionLineType,
  BaseEdge,
  EdgeLabelRenderer,
  getSmoothStepPath,
  type Node,
  type Edge,
  type EdgeProps,
  type Connection,
  type Viewport,
  type ReactFlowInstance,
  BackgroundVariant,
  MarkerType,
  Panel,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { X, Check, Loader2, LayoutDashboard, Link2, Save } from 'lucide-react'
import { designerApi } from '@/api/designer'
import { Badge } from '@/components/ui/badge'
import { Modal } from '@/components/ui/modal'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/select'
import { cn } from '@/utils/cn'
import { useOrgTableAccess } from '@/components/layout/orgTableAccess'
import type { Table, TableRelationship } from '@/types'

const REL_TYPES = [
  { value: 'one_to_one',  label: '1 : 1  — One-to-One' },
  { value: 'one_to_many', label: '1 : N  — One-to-Many' },
  { value: 'many_to_one', label: 'N : 1  — Many-to-One' },
]

const REL_LABEL: Record<string, string> = {
  one_to_one:  '1:1',
  one_to_many: '1:N',
  many_to_one: 'N:1',
  many_to_many: 'N:M',
}

// A foreign key holds the related table's `id` (a UUID / VARCHAR(36)), so only
// string-backed columns can serve as one. These field types map to non-string
// physical columns (numeric / temporal / boolean / binary / computed) and can
// never hold an id — exclude them from the FK-field picker.
const FK_INCAPABLE_TYPES = new Set([
  'number', 'integer', 'bigint', 'smallint', 'decimal', 'real', 'double_precision', 'currency',
  'date', 'datetime', 'timestamp', 'timestamptz', 'time',
  'boolean', 'checkbox', 'json', 'jsonb', 'file', 'svg', 'formula', 'sequence',
])

/** True when a field can act as a foreign key (its column can store a UUID id). */
function canBeForeignKey(field: { is_system?: boolean; field_type: string }): boolean {
  return !field.is_system && !FK_INCAPABLE_TYPES.has(field.field_type)
}

// ── TableNode ─────────────────────────────────────────────────────────────────

function TableNode({ data, selected }: { data: { table: Table }; selected?: boolean }) {
  const { table } = data
  const fields = table.fields ?? []
  // A read-only copy of another org's shared table gets the accent styling.
  const isShared = !!table.share_subscription_id
  const isLinked = !!table.is_linked || isShared

  return (
    <div
      className={cn(
        'min-w-[230px] rounded-xl border shadow-2xl transition-all duration-150',
        selected
          ? isLinked ? 'border-accent/70 shadow-accent/10' : 'border-primary/70 shadow-primary/10'
          : isLinked ? 'border-accent/40 hover:border-accent/60' : 'border-border hover:border-border/70',
      )}
      style={{ background: 'hsl(var(--card))', fontFamily: 'Inter, system-ui, sans-serif' }}
    >
      <Handle type="source" position={Position.Right} style={{ background: isLinked ? 'hsl(var(--accent))' : 'hsl(var(--primary))', width: 9, height: 9, border: '2px solid hsl(var(--card))', right: -5 }} />
      <Handle type="target" position={Position.Left} style={{ background: isLinked ? 'hsl(var(--accent))' : 'hsl(var(--primary))', width: 9, height: 9, border: '2px solid hsl(var(--card))', left: -5 }} />

      <div
        className="px-3 py-2.5 rounded-t-xl border-b border-border"
        style={{ background: isLinked ? 'hsl(var(--accent) / 0.08)' : 'hsl(var(--primary) / 0.08)' }}
      >
        <div className="flex items-center gap-2">
          {isLinked
            ? <Link2 className="h-3 w-3 text-accent shrink-0" />
            : <div className="h-2 w-2 rounded-full bg-primary shrink-0" />}
          <p className="text-sm font-semibold text-foreground truncate">{table.name}</p>
          {isLinked && (
            <span
              className="ml-auto text-[9px] font-medium text-accent border border-accent/30 bg-accent/10 px-1 py-0.5 rounded shrink-0"
              title={isShared ? `Read-only copy shared by ${table.replica?.provider_org_name ?? 'another organization'}` : undefined}
            >
              {isShared ? 'Shared · read-only' : 'Linked'}
            </span>
          )}
        </div>
        <p className="text-[10px] text-muted-foreground font-mono mt-0.5 truncate pl-4">{table.physical_table_name}</p>
      </div>

      <div className="p-1.5 space-y-px">
        {fields.map((f) => (
          <div key={f.id} className="flex items-center justify-between gap-2 px-1.5 py-1 rounded-md hover:bg-primary/5 transition-colors">
            <span className="text-xs text-foreground/85 font-mono truncate max-w-[120px]">{f.name}</span>
            <div className="flex items-center gap-1 shrink-0">
              {f.is_primary_key && <Badge variant="default" className="text-[9px] h-4 px-1">PK</Badge>}
              {f.is_unique && !f.is_primary_key && <Badge variant="warning" className="text-[9px] h-4 px-1">UQ</Badge>}
              {f.is_indexed && <Badge variant="info" className="text-[9px] h-4 px-1">IDX</Badge>}
              {f.is_system && !f.is_primary_key && <Badge variant="secondary" className="text-[9px] h-4 px-1">SYS</Badge>}
              <span className="text-[9px] text-muted-foreground/60 font-mono">{f.field_type}</span>
            </div>
          </div>
        ))}
        {fields.length === 0 && (
          <p className="text-[10px] text-muted-foreground/50 px-2 py-1.5 italic">No fields yet</p>
        )}
      </div>

      {fields.length > 0 && (
        <div className="px-3 py-1.5 border-t border-border rounded-b-xl">
          <p className="text-[10px] text-muted-foreground/40">{fields.length} field{fields.length !== 1 ? 's' : ''}</p>
        </div>
      )}
    </div>
  )
}

// ── RelationshipEdge ──────────────────────────────────────────────────────────

function RelEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, label, markerEnd, style, selected }: EdgeProps) {
  const [hovered, setHovered] = useState(false)
  const [edgePath, labelX, labelY] = getSmoothStepPath({ sourceX, sourceY, sourcePosition, targetX, targetY, targetPosition })
  const active = selected || hovered

  return (
    <>
      <BaseEdge
        path={edgePath}
        markerEnd={markerEnd as string}
        style={{
          ...style as React.CSSProperties,
          strokeWidth: active ? 2 : 1.5,
          stroke: active ? 'hsl(var(--primary))' : 'hsl(var(--primary) / 0.7)',
          transition: 'stroke 0.15s, stroke-width 0.15s',
        }}
      />
      <EdgeLabelRenderer>
        <div
          style={{ position: 'absolute', transform: `translate(-50%, -50%) translate(${labelX}px,${labelY}px)`, pointerEvents: 'all' }}
          className="nodrag nopan"
          onMouseEnter={() => setHovered(true)}
          onMouseLeave={() => setHovered(false)}
        >
          <div className={cn(
            'flex items-center gap-1.5 rounded-lg px-2 py-1 text-[11px] border transition-all duration-150 cursor-default',
            active
              ? 'bg-secondary border-primary/40 text-foreground shadow-lg shadow-primary/10'
              : 'bg-card border-border text-muted-foreground',
          )}>
            <span className="font-medium">{label as string}</span>
            {hovered && (
              <button
                onClick={() => (data as { onDelete?: (id: string) => void })?.onDelete?.(id)}
                className="text-muted-foreground/60 hover:text-destructive transition-colors ml-0.5 flex items-center"
                title="Delete relationship"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>
      </EdgeLabelRenderer>
    </>
  )
}

const nodeTypes = { tableNode: TableNode }
const edgeTypes = { relEdge: RelEdge }

// ── Helpers ───────────────────────────────────────────────────────────────────

type SavedPositions = Record<string, { x: number; y: number }>

function buildNodes(tables: Table[], savedPositions: SavedPositions): Node[] {
  return tables.map((t, i) => ({
    id: t.id,
    type: 'tableNode',
    position: savedPositions[t.id] ?? { x: (i % 4) * 300 + 40, y: Math.floor(i / 4) * 340 + 40 },
    data: { table: t },
  }))
}


function edgeLabel(rel: TableRelationship): string {
  const card = REL_LABEL[rel.relationship_type] ?? rel.relationship_type
  if (rel.relationship_type === 'many_to_many' && rel.junction_table_name) {
    return `${card}  via ${rel.junction_table_name}`
  }
  if (rel.fk_column_name) {
    // For one_to_many the FK lives on the target (many) side: source.id → target.fk_column
    const arrow = rel.relationship_type === 'one_to_many'
      ? `id → ${rel.fk_column_name}`
      : `${rel.fk_column_name} → id`
    return `${card}  ${arrow}`
  }
  return card
}

function buildEdges(rels: TableRelationship[], tables: Table[], onDelete: (id: string) => void): Edge[] {
  const edges = rels.map((r) => {
    // N:1 is stored as drawn (many→one) but must render as one→many so the
    // arrowhead always points at the "many" side.  Swap source/target for display only.
    const flip = r.relationship_type === 'many_to_one'
    const displayRel: TableRelationship = flip
      ? { ...r, relationship_type: 'one_to_many' }
      : r
    return {
      id: r.id,
      source: flip ? r.to_table_id : r.from_table_id,
      target: flip ? r.from_table_id : r.to_table_id,
      type: 'relEdge',
      label: edgeLabel(displayRel),
      data: { onDelete },
      markerEnd: { type: MarkerType.ArrowClosed, color: 'hsl(var(--primary) / 0.7)' },
      style: { stroke: 'hsl(var(--primary) / 0.7)', strokeWidth: 1.5 },
    }
  })

  // Synthetic edges for fields with related_table_id not already covered by a TableRelationship.
  // Cover both directions so a one_to_many A→B (stored as from=A,to=B) blocks the
  // synthetic edge from B's FK field (pair B:A) and vice-versa.
  const tableMap = new Map(tables.map((t) => [t.id, t]))
  const coveredPairs = new Set(rels.flatMap((r) => [
    `${r.from_table_id}:${r.to_table_id}`,
    `${r.to_table_id}:${r.from_table_id}`,
  ]))
  for (const table of tables) {
    for (const field of table.fields ?? []) {
      if (!field.related_table_id) continue
      if (!tableMap.has(field.related_table_id)) continue
      const pair = `${table.id}:${field.related_table_id}`
      if (coveredPairs.has(pair)) continue
      coveredPairs.add(pair)
      edges.push({
        id: `field_${field.id}`,
        source: field.related_table_id,
        target: table.id,
        type: 'relEdge',
        label: `N:1  ${field.name} → id`,
        // Synthetic FK edges have no schema-level relationship row, so
        // there's nothing to delete. Provide a no-op so the typed edge
        // shape's `data.onDelete` requirement is satisfied.
        data: { onDelete: () => {} },
        markerEnd: { type: MarkerType.ArrowClosed, color: 'hsl(var(--primary) / 0.5)' },
        // Dashed to visually distinguish from real schema-level edges.
        // strokeDasharray isn't in the synthetic edge style's pinned shape;
        // cast through `unknown` so SVG-native CSS properties pass through.
        style: { stroke: 'hsl(var(--primary) / 0.5)', strokeWidth: 1.5, strokeDasharray: '5 4' } as unknown as { stroke: string; strokeWidth: number },
      })
    }
  }

  return edges
}

// ── Auto-layout (layered / Sugiyama-style) ────────────────────────────────────

const H_GAP = 360   // horizontal gap between columns
const V_GAP = 60    // vertical gap between nodes
const NODE_W = 260  // approximate node width
const NODE_BASE_H = 90 // header + footer
const FIELD_ROW_H = 28 // per field row

function nodeHeight(node: Node): number {
  const fields = (node.data as { table: Table }).table?.fields ?? []
  return NODE_BASE_H + Math.max(fields.length, 1) * FIELD_ROW_H
}

function computeAutoLayout(nodes: Node[], edges: Edge[]): Record<string, { x: number; y: number }> {
  if (nodes.length === 0) return {}

  const nodeIds = new Set(nodes.map((n) => n.id))

  // Build adjacency list and in-degree map
  const children: Record<string, string[]> = {}
  const inDeg: Record<string, number> = {}
  for (const n of nodes) { children[n.id] = []; inDeg[n.id] = 0 }
  for (const e of edges) {
    if (nodeIds.has(e.source) && nodeIds.has(e.target) && e.source !== e.target) {
      children[e.source].push(e.target)
      inDeg[e.target]++
    }
  }

  // Kahn's topological sort — each node is queued exactly once (when its
  // in-degree hits 0), so cycles can't cause infinite loops.
  // We accumulate the longest path rank via `pending` before finalising.
  const pending: Record<string, number> = {}
  const rank: Record<string, number> = {}
  for (const n of nodes) pending[n.id] = 0

  const queue: string[] = nodes.filter((n) => inDeg[n.id] === 0).map((n) => n.id)
  // If every node is in a cycle, break it by seeding with the first node
  if (queue.length === 0) queue.push(nodes[0].id)

  let qi = 0
  while (qi < queue.length) {
    const cur = queue[qi++]
    rank[cur] = pending[cur]
    for (const nxt of children[cur]) {
      // Propagate the longest-path rank to each successor
      pending[nxt] = Math.max(pending[nxt] ?? 0, rank[cur] + 1)
      inDeg[nxt]--
      if (inDeg[nxt] === 0) queue.push(nxt)
    }
  }
  // Nodes still in a cycle (never reached in-degree 0) fall back to rank 0
  for (const n of nodes) if (rank[n.id] === undefined) rank[n.id] = 0

  // Group nodes by column rank
  const byRank: Record<number, Node[]> = {}
  for (const n of nodes) {
    const r = rank[n.id]
    if (!byRank[r]) byRank[r] = []
    byRank[r].push(n)
  }

  const positions: Record<string, { x: number; y: number }> = {}
  const cols = Object.keys(byRank).map(Number).sort((a, b) => a - b)

  for (const r of cols) {
    const col = byRank[r]
    const x = r * (NODE_W + H_GAP)
    // Vertically centre the column
    const colH = col.reduce((s, n) => s + nodeHeight(n) + V_GAP, -V_GAP)
    let y = -colH / 2
    for (const n of col) {
      positions[n.id] = { x, y }
      y += nodeHeight(n) + V_GAP
    }
  }

  return positions
}

// ── Inner canvas ──────────────────────────────────────────────────────────────

interface CreateRelArgs {
  source: string; target: string; relType: string
  fromFieldId: string   // field on source table (used for many_to_one / one_to_one)
  toFieldId: string     // field on target table (used for one_to_many)
}

interface CanvasProps {
  tables: Table[]
  rels: TableRelationship[]
  savedPositions: SavedPositions
  savedViewport: Viewport
  pendingConn: Connection | null
  setPendingConn: (c: Connection | null) => void
  relType: string
  setRelType: (v: string) => void
  onCreateRel: (args: CreateRelArgs) => void
  onDeleteRel: (id: string) => void
  onSaveLayout: (positions: SavedPositions, viewport: Viewport) => void
  saveStatus: 'idle' | 'saving' | 'saved'
  isCreatingRel: boolean
}

function DesignerCanvas({
  tables, rels, savedPositions, savedViewport,
  pendingConn, setPendingConn,
  relType, setRelType,
  onCreateRel, onDeleteRel, onSaveLayout,
  saveStatus,
  isCreatingRel,
}: CanvasProps) {
  const { fitView, getViewport } = useReactFlow()
  // React Flow's own parts (controls, minimap) follow the app theme.
  const { resolvedTheme } = useTheme()
  const flowColorMode = isLightTheme(resolvedTheme) ? 'light' : 'dark'
  // Explicit generics — without them the empty-array initialiser narrows
  // to `never[]`, which then rejects any later setNodes / setEdges call
  // with a real Node[] / Edge[]. Pin to the same xyflow primitive types
  // used elsewhere in the designer.
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([])
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  const [selectedFieldId, setSelectedFieldId] = useState('')
  const viewportRef = useRef<Viewport>(savedViewport)
  const initialLoad = useRef(true)
  // Capture saved positions once — only used for initial placement.
  // We intentionally do NOT update this ref when savedPositions changes
  // so that save-mutation responses don't cause nodes to jump.
  const initialPositionsRef = useRef(savedPositions)

  const sourceTable = tables.find((t) => t.id === pendingConn?.source)
  const targetTable = tables.find((t) => t.id === pendingConn?.target)

  // Reset field selection when a new connection is drawn
  useEffect(() => {
    if (pendingConn) setSelectedFieldId('')
  }, [pendingConn])

  // Build nodes from tables.
  // savedPositions is intentionally excluded from deps — we only use it for the
  // initial placement via initialPositionsRef.  Subsequent saves update the cache
  // (changing savedPositions) but must NOT overwrite the current dragged positions.
  useEffect(() => {
    setNodes((prev) => {
      // Keep current ReactFlow positions for nodes that already exist
      const currentPositions: SavedPositions = {}
      for (const n of prev) currentPositions[n.id] = n.position
      // New nodes fall back to DB-saved positions, then to grid default
      const positions = { ...initialPositionsRef.current, ...currentPositions }
      return buildNodes(tables, positions)
    })
    // A saved layout restores its exact pan/zoom in onInit (fires once the pane
    // is measured, so it sticks). Only auto-frame when there is NO saved layout
    // yet — otherwise fitView would re-zoom and change the apparent spacing.
    if (tables.length > 0 && initialLoad.current) {
      initialLoad.current = false
      const hasSavedLayout = Object.keys(initialPositionsRef.current).length > 0
      if (!hasSavedLayout) {
        setTimeout(() => fitView({ padding: 0.35, duration: 200, maxZoom: 0.85 }), 50)
      }
    }
  }, [tables, setNodes, fitView])

  useEffect(() => {
    setEdges(buildEdges(rels, tables, onDeleteRel))
  }, [rels, tables, onDeleteRel]) // eslint-disable-line react-hooks/exhaustive-deps

  // Restore the user's finalized pan/zoom exactly as they left it. onInit fires
  // once the ReactFlow pane is measured and the d3-zoom instance is ready, so an
  // instant setViewport here reliably sticks (a setViewport on a mount-timer
  // raced the measurement pass and snapped back). (PITAI-320)
  const onInit = useCallback((instance: ReactFlowInstance) => {
    if (Object.keys(initialPositionsRef.current).length > 0) {
      instance.setViewport(viewportRef.current)
    }
  }, [])

  // Explicit save. Auto-saving on every drag/pan proved fragile — a stale or
  // empty node set could persist default grid positions OVER the user's real
  // layout. Saving only on an explicit click, straight from the live `nodes`
  // state + current viewport, captures one consistent snapshot. (PITAI-320)
  const handleSaveLayoutClick = useCallback(() => {
    if (nodes.length === 0) return
    const positions: SavedPositions = {}
    for (const n of nodes) positions[n.id] = n.position
    onSaveLayout(positions, getViewport())
  }, [nodes, getViewport, onSaveLayout])

  const onConnect = useCallback((connection: Connection) => setPendingConn(connection), [setPendingConn])

  const handleAutoLayout = useCallback(() => {
    const newPositions = computeAutoLayout(nodes, edges)
    const updated = nodes.map((n) => ({ ...n, position: newPositions[n.id] ?? n.position }))
    setNodes(updated)
    // Auto Layout only rearranges; the user clicks "Save Layout" to persist it.
    setTimeout(() => fitView({ padding: 0.25, duration: 500, maxZoom: 0.9 }), 30)
  }, [nodes, edges, setNodes, fitView])

  return (
    <>
      {tables.length === 0 && (
        <div className="absolute inset-0 flex items-center justify-center z-10 pointer-events-none">
          <div className="text-center space-y-1">
            <p className="text-muted-foreground text-sm font-medium">No tables yet</p>
            <p className="text-muted-foreground/60 text-xs">Create tables first, then come back to design relationships.</p>
          </div>
        </div>
      )}

      <ReactFlow
        colorMode={flowColorMode}
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={onConnect}
        onInit={onInit}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        defaultViewport={savedViewport}
        connectionLineStyle={{ stroke: 'hsl(var(--primary))', strokeWidth: 2, strokeDasharray: '5 5' }}
        connectionLineType={ConnectionLineType.SmoothStep}
        style={{ background: 'hsl(var(--background))', width: '100%', height: '100%' }}
      >
        <Background variant={BackgroundVariant.Dots} color="hsl(var(--border))" gap={24} size={1} />
        <Controls style={{ border: '1px solid hsl(var(--border))', borderRadius: '10px', overflow: 'hidden' }} />
        <Panel position="top-right">
          <div className="flex items-center gap-2">
            <button
              onClick={handleAutoLayout}
              title="Auto-arrange nodes"
              className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs font-medium shadow-sm transition-colors bg-card border-border text-foreground hover:bg-secondary hover:border-primary/40"
            >
              <LayoutDashboard className="h-3.5 w-3.5 text-primary" />
              Auto Layout
            </button>
            <button
              onClick={handleSaveLayoutClick}
              disabled={saveStatus === 'saving'}
              title="Save the current table positions, pan & zoom"
              className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs font-medium shadow-sm transition-colors bg-primary text-primary-foreground border-primary hover:bg-primary/90 disabled:opacity-60"
            >
              {saveStatus === 'saving' ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : saveStatus === 'saved' ? (
                <Check className="h-3.5 w-3.5" />
              ) : (
                <Save className="h-3.5 w-3.5" />
              )}
              {saveStatus === 'saved' ? 'Saved' : 'Save Layout'}
            </button>
          </div>
        </Panel>
        <MiniMap
          style={{ background: 'hsl(var(--card))', border: '1px solid hsl(var(--border))', borderRadius: '8px' }}
          nodeColor="hsl(var(--primary) / 0.6)"
          maskColor="hsl(var(--background) / 0.7)"
        />
      </ReactFlow>

      {pendingConn && (() => {
        // For 1:N, the FK lives on the "many" side = target table.
        // For N:1 / 1:1, the FK lives on the source table.
        const fkOnTarget = relType === 'one_to_many'
        const fkTable = fkOnTarget ? targetTable : sourceTable

        return (
          <Modal open={!!pendingConn} onClose={() => setPendingConn(null)} title="Create Relationship" size="sm"
            description={`${sourceTable?.name ?? '?'}  →  ${targetTable?.name ?? '?'}`}>
            <div className="space-y-4">
              <Select label="Relationship Type" value={relType} onValueChange={(v) => { setRelType(v); setSelectedFieldId('') }} options={REL_TYPES} />

              <Select
                label={`FK field on "${fkTable?.name ?? '…'}" (the "many" side)`}
                value={selectedFieldId}
                onValueChange={setSelectedFieldId}
                options={(fkTable?.fields ?? [])
                  .filter(canBeForeignKey)
                  .map((f) => ({ value: f.id, label: `${f.name}  (${f.field_type})` }))}
                placeholder="Select a field…"
              />
              {fkTable && (fkTable.fields ?? []).filter(canBeForeignKey).length === 0 && (
                <p className="text-[11px] text-warning">
                  "{fkTable.name}" has no column that can hold a foreign key. Add a text/relation field on it first.
                </p>
              )}

              <p className="text-xs text-muted-foreground">
                {relType === 'one_to_one'  && `Each record in "${sourceTable?.name}" maps to exactly one in "${targetTable?.name}".`}
                {relType === 'one_to_many' && `One "${sourceTable?.name}" can relate to many "${targetTable?.name}" records. The FK column lives on "${targetTable?.name}".`}
                {relType === 'many_to_one' && `Many "${sourceTable?.name}" records relate to one "${targetTable?.name}". The FK column lives on "${sourceTable?.name}".`}
              </p>
              <div className="flex justify-end gap-2">
                <Button variant="outline" onClick={() => setPendingConn(null)}>Cancel</Button>
                <Button
                  onClick={() => {
                    if (!pendingConn) return
                    onCreateRel({
                      source: pendingConn.source!,
                      target: pendingConn.target!,
                      relType,
                      fromFieldId: fkOnTarget ? '' : selectedFieldId,
                      toFieldId: fkOnTarget ? selectedFieldId : '',
                    })
                  }}
                  isLoading={isCreatingRel}
                  disabled={!selectedFieldId}
                >
                  Create
                </Button>
              </div>
            </div>
          </Modal>
        )
      })()}
    </>
  )
}

// ── Main component ────────────────────────────────────────────────────────────

export function DatabaseDesigner() {
  // An org screen: every table in the org on one canvas, arranged once for the
  // whole org. Writes need table:edit in some app of the org (OrgTablesWrapper).
  const { orgId } = useParams<{ orgId: string }>()
  const canEdit = useOrgTableAccess()?.can.edit === true
  const qc = useQueryClient()

  const [pendingConn, setPendingConn] = useState<Connection | null>(null)
  const [relType, setRelType] = useState('one_to_many')
  const [saveStatus, setSaveStatus] = useState<'idle' | 'saving' | 'saved'>('idle')
  const savedTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)

  // Single query for the designer layout — includes positions, viewport, relationships, AND tables with fields
  const { data: layout, isLoading: layoutLoading } = useQuery({
    queryKey: ['designer-layout', orgId, 'org'],
    queryFn: () => designerApi.getOrgLayout(orgId!),
    enabled: !!orgId,
  })

  const savedPositions: SavedPositions = layout?.node_positions ?? {}
  const savedViewport: Viewport = layout?.viewport ?? { x: 0, y: 0, zoom: 0.7 }
  const tables: Table[] = layout?.tables ?? []
  const rels: TableRelationship[] = layout?.relationships ?? []

  const saveLayoutMutation = useMutation({
    mutationFn: (data: { node_positions: SavedPositions; viewport: Viewport }) =>
      designerApi.saveOrgLayout(orgId!, data),
    onMutate: () => setSaveStatus('saving'),
    onSuccess: (data) => {
      // Only update the position/viewport slice of the cache — do NOT replace the
      // entire layout. Replacing the whole object would give `tables` a new array
      // reference, trigger the buildNodes useEffect, and cause nodes to visually
      // jump as if auto-layout ran again.
      qc.setQueryData(['designer-layout', orgId, 'org'], (old: typeof layout) =>
        old
          ? { ...old, node_positions: data.node_positions, viewport: data.viewport }
          : data,
      )
      setSaveStatus('saved')
      clearTimeout(savedTimer.current)
      savedTimer.current = setTimeout(() => setSaveStatus('idle'), 2000)
    },
    onError: () => setSaveStatus('idle'),
  })

  const createRelMutation = useMutation({
    mutationFn: (args: CreateRelArgs) =>
      designerApi.createOrgRelationship(orgId!, {
        from_table_id: args.source,
        to_table_id: args.target,
        relationship_type: args.relType,
        from_field_id: args.fromFieldId,
        to_field_id: args.toFieldId,
      }),
    onSuccess: (newRel) => {
      // Merge new relationship into cached layout
      qc.setQueryData(['designer-layout', orgId, 'org'], (old: typeof layout) =>
        old ? { ...old, relationships: [...(old.relationships ?? []), newRel] } : old,
      )
      setPendingConn(null)
      setRelType('one_to_many')
    },
  })

  const deleteRelMutation = useMutation({
    mutationFn: (relId: string) => designerApi.deleteRelationship(orgId!, '', relId),
    onSuccess: (_, relId) => {
      qc.setQueryData(['designer-layout', orgId, 'org'], (old: typeof layout) =>
        old ? { ...old, relationships: (old.relationships ?? []).filter((r: TableRelationship) => r.id !== relId) } : old,
      )
    },
  })

  // Use a ref so handleSaveLayout keeps a stable identity even though
  // saveLayoutMutation.mutate is a new reference on every render — this keeps the
  // DesignerCanvas `onSaveLayout` prop stable so its callbacks don't churn.
  const saveMutateRef = useRef(saveLayoutMutation.mutate)
  saveMutateRef.current = saveLayoutMutation.mutate

  const handleSaveLayout = useCallback(
    (positions: SavedPositions, viewport: Viewport) => {
      // A read-only viewer can still pan and arrange the canvas for themselves;
      // only the shared, org-wide arrangement needs edit rights.
      if (canEdit) saveMutateRef.current({ node_positions: positions, viewport })
    },
    [canEdit],
  )

  const handleDeleteRel = useCallback((relId: string) => deleteRelMutation.mutate(relId), [deleteRelMutation])

  return (
    <div className="-m-6 flex flex-col" style={{ height: 'calc(100vh - 48px)' }}>
      {/* Toolbar — matches the PageHeader treatment used elsewhere (e.g.
          Data Grids): title in `text-xl font-semibold text-foreground`,
          description in `text-sm text-muted-foreground`, page background
          so it doesn't visually fuse with the Topbar above. */}
      <div className="px-6 py-4 border-b border-border bg-background flex items-start justify-between gap-4 shrink-0">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold text-foreground">Database Designer</h1>
          <p className="text-sm text-muted-foreground mt-1">
            Drag from a table's{' '}
            <span className="text-primary font-medium">● handle</span>{' '}
            to another table to create a relationship. Hover a relation to delete it.
          </p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {/* Auto-save indicator */}
          <div className="flex items-center gap-1.5 text-xs">
            {saveStatus === 'saving' && (
              <>
                <Loader2 className="h-3 w-3 animate-spin text-muted-foreground" />
                <span className="text-muted-foreground">Saving…</span>
              </>
            )}
            {saveStatus === 'saved' && (
              <>
                <Check className="h-3 w-3 text-success" />
                <span className="text-muted-foreground">Saved</span>
              </>
            )}
          </div>
          <Badge variant="secondary" className="text-xs">
            {tables.length} table{tables.length !== 1 ? 's' : ''}
          </Badge>
          <Badge variant="outline" className="text-xs">
            {rels.length} relation{rels.length !== 1 ? 's' : ''}
          </Badge>
        </div>
      </div>

      {/* Canvas */}
      <div style={{ flex: 1, minHeight: 0, position: 'relative', overflow: 'hidden' }}>
        {layoutLoading && (
          <div className="absolute inset-0 flex items-center justify-center">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        )}
        {!layoutLoading && <ReactFlowProvider>
          <DesignerCanvas
            tables={tables}
            rels={rels}
            savedPositions={savedPositions}
            savedViewport={savedViewport}
            pendingConn={pendingConn}
            setPendingConn={setPendingConn}
            relType={relType}
            setRelType={setRelType}
            onCreateRel={(args) => createRelMutation.mutate(args)}
            onDeleteRel={handleDeleteRel}
            onSaveLayout={handleSaveLayout}
            saveStatus={saveStatus}
            isCreatingRel={createRelMutation.isPending}
          />
        </ReactFlowProvider>}
      </div>
    </div>
  )
}

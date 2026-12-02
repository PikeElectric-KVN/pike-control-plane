import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { GitBranch, RotateCcw, Clock, ExternalLink, ArrowUpRight } from 'lucide-react'
import { useState } from 'react'
import { publishingApi } from '@/api/publishing'
import { appsApi } from '@/api/apps'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Modal } from '@/components/ui/modal'
import { Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { formatDateTime } from '@/utils/formatters'
import type { AppVersion } from '@/types'
import { metaApi, promotionsApi } from '@/api/promotions'
import { RequestPromotionModal } from '@/components/promotions/RequestPromotionModal'
import { PromotionHistory } from '@/components/promotions/PromotionHistory'

export function PublishPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const qc = useQueryClient()
  const [showPublish, setShowPublish] = useState(false)
  const [showRevert, setShowRevert] = useState<AppVersion | null>(null)
  const [releaseNotes, setReleaseNotes] = useState('')
  const [showPromote, setShowPromote] = useState(false)

  // Promotion to the next environment. Only shown when this install has one.
  const { data: promoTargets } = useQuery({
    queryKey: ['promotions', 'targets'],
    queryFn: () => promotionsApi.targets(),
    staleTime: 60_000,
  })
  const canPromote = (promoTargets?.targets.length ?? 0) > 0
  // Versions arrive only by promotion in this environment: no Publish / Revert.
  const { data: meta } = useQuery({ queryKey: ['meta'], queryFn: metaApi.get, staleTime: Infinity })
  const promotionOnly = !!meta?.publish_via_promotion_only
  const { data: promotions = [] } = useQuery({
    queryKey: ['promotions', 'app', appId],
    queryFn: () => promotionsApi.listForApp(appId!),
    enabled: !!appId && canPromote,
  })

  const { data: app } = useQuery({
    queryKey: ['app', orgId, appId],
    queryFn: () => appsApi.get(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: versions = [] } = useQuery({
    queryKey: ['versions', orgId, appId],
    queryFn: () => publishingApi.versions(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: diff } = useQuery({
    queryKey: ['diff', orgId, appId],
    queryFn: () => publishingApi.diff(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const publishMutation = useMutation({
    mutationFn: () => publishingApi.publish(orgId!, appId!, { release_notes: releaseNotes }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['versions', orgId, appId] })
      qc.invalidateQueries({ queryKey: ['app', orgId, appId] })
      qc.invalidateQueries({ queryKey: ['diff', orgId, appId] })
      setShowPublish(false)
      setReleaseNotes('')
    },
  })

  const revertMutation = useMutation({
    mutationFn: (versionNumber: number) => publishingApi.revert(orgId!, appId!, versionNumber),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['versions', orgId, appId] })
      qc.invalidateQueries({ queryKey: ['app', orgId, appId] })
      qc.invalidateQueries({ queryKey: ['diff', orgId, appId] })
      setShowRevert(null)
    },
  })

  const currentVersionNumber = versions[0]?.version_number ?? 0

  return (
    <div>
      <PageHeader
        title="Publishing"
        description="Manage app versions and publishing"
        actions={
          <div className="flex items-center gap-2">
            {app?.status === 'published' && (
              <Button
                variant="outline"
                onClick={() => window.open(`/published/${orgId}/${appId}`, '_blank')}
              >
                <ExternalLink className="h-4 w-4" />
                Open Published App
              </Button>
            )}
            {!promotionOnly && (
              <Button onClick={() => setShowPublish(true)}>
                <GitBranch className="h-4 w-4" />
                Publish
              </Button>
            )}
          </div>
        }
      />

      {promotionOnly && (
        <div className="mb-4 rounded-md border border-info/30 bg-info/5 px-3 py-2 text-xs text-info">
          New versions arrive here only by promotion from the environment below, so version numbers match everywhere.
          Make changes there and promote them.
        </div>
      )}

      {/* Current status */}
      <Card className="mb-6">
        <CardHeader>
          <CardTitle className="text-sm">Current Status</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="flex items-center gap-4">
            <Badge variant={app?.status === 'published' ? 'success' : 'secondary'}>
              {app?.status ?? 'draft'}
            </Badge>
            <span className="text-sm text-muted-foreground">
              Version {currentVersionNumber}
            </span>
          </div>
          {diff && (
            <div className="mt-3 space-y-1">
              {diff.added.length > 0 && (
                <p className="text-xs text-success">+ {diff.added.join(', ')} added</p>
              )}
              {diff.removed.length > 0 && (
                <p className="text-xs text-destructive">− {diff.removed.join(', ')} removed</p>
              )}
              {diff.modified.length > 0 && (
                <p className="text-xs text-warning">~ {diff.modified.join(', ')} modified</p>
              )}
              {diff.added.length === 0 && diff.removed.length === 0 && diff.modified.length === 0 && (
                <p className="text-xs text-muted-foreground">No changes since last publish</p>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {canPromote && (
        <Card className="mb-6">
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle className="text-sm">Promote</CardTitle>
              <p className="text-xs text-muted-foreground mt-1">
                Send a published version to {promoTargets!.targets.join(' / ')}. That environment's super admin approves it.
              </p>
            </div>
            <Button size="sm" variant="outline" onClick={() => setShowPromote(true)}>
              <ArrowUpRight className="h-4 w-4" />Request promotion
            </Button>
          </CardHeader>
          <CardContent>
            <PromotionHistory requests={promotions.slice(0, 10)} />
          </CardContent>
        </Card>
      )}

      {/* Version history */}
      <h2 className="text-sm font-semibold text-foreground mb-3 flex items-center gap-2">
        <Clock className="h-4 w-4" />
        Version History
      </h2>
      <div className="space-y-2 max-h-[60vh] overflow-y-auto pr-1">
        {versions.map((v) => (
          <Card key={v.id}>
            <CardContent className="flex items-center justify-between py-3">
              <div>
                <div className="flex items-center gap-2">
                  <Badge variant="outline">v{v.version_number}</Badge>
                  {v.reverted_from && (
                    <Badge variant="secondary" className="text-[10px]">
                      reverted from v{v.reverted_from}
                    </Badge>
                  )}
                  {v.release_notes && (
                    <span className="text-sm text-foreground">{v.release_notes}</span>
                  )}
                </div>
                <p className="text-xs text-muted-foreground mt-1">
                  {formatDateTime(v.created_at)}
                </p>
              </div>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setShowRevert(v)}
                disabled={promotionOnly || v.version_number === currentVersionNumber}
                title={promotionOnly ? 'Versions arrive only by promotion in this environment' : undefined}
              >
                <RotateCcw className="h-3.5 w-3.5 mr-1" />
                Revert
              </Button>
            </CardContent>
          </Card>
        ))}
        {versions.length === 0 && (
          <p className="text-sm text-muted-foreground text-center py-8">No versions published yet</p>
        )}
      </div>

      {/* Publish modal */}
      <Modal open={showPublish} onClose={() => setShowPublish(false)} title="Publish App" size="sm">
        <div className="flex flex-col gap-4 max-h-[70vh]">
          <div className="overflow-y-auto flex-1 space-y-4 pr-1">
            {diff && (diff.added.length > 0 || diff.removed.length > 0 || diff.modified.length > 0) ? (
              <div className="rounded-md border border-border bg-surface p-3 space-y-1">
                <p className="text-xs font-semibold text-muted-foreground mb-2">Changes in this publish</p>
                {diff.added.map((s) => <p key={s} className="text-xs text-success">+ {s}</p>)}
                {diff.removed.map((s) => <p key={s} className="text-xs text-destructive">− {s}</p>)}
                {diff.modified.map((s) => <p key={s} className="text-xs text-warning">~ {s}</p>)}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">No changes since last publish.</p>
            )}
            <Textarea
              label="Release notes (optional)"
              placeholder="What changed in this version?"
              value={releaseNotes}
              onChange={(e) => setReleaseNotes(e.target.value)}
            />
          </div>
          <div className="flex justify-end gap-2 shrink-0 border-t border-border pt-4">
            <Button variant="outline" onClick={() => setShowPublish(false)}>Cancel</Button>
            <Button onClick={() => publishMutation.mutate()} isLoading={publishMutation.isPending}>
              Publish
            </Button>
          </div>
        </div>
      </Modal>

      {canPromote && showPromote && (
        <RequestPromotionModal
          open
          onClose={() => setShowPromote(false)}
          kind="app"
          orgId={orgId!}
          appId={appId}
          appName={app?.name}
        />
      )}

      {/* Revert confirm */}
      <Modal
        open={!!showRevert}
        onClose={() => setShowRevert(null)}
        title={`Revert to v${showRevert?.version_number}`}
        size="sm"
      >
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            This will restore the app schema from version {showRevert?.version_number} and create
            a new version entry. Your current unpublished changes will be lost.
          </p>
          {showRevert?.release_notes && (
            <p className="text-xs text-foreground border border-border rounded-md px-3 py-2 bg-surface">
              "{showRevert.release_notes}"
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setShowRevert(null)}>Cancel</Button>
            <Button
              variant="destructive"
              onClick={() => showRevert && revertMutation.mutate(showRevert.version_number)}
              isLoading={revertMutation.isPending}
            >
              Revert to v{showRevert?.version_number}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}

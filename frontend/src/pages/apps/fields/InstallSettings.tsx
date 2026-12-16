import { useId, useState } from 'react'
import type { Schemas } from '../../../api/client'
import { useApi } from '../../../api/useApi'
import { Field, Select } from '../../../components/ui/Field'
import { Skeleton } from '../../../components/ui/Skeleton'
import { GpuField } from './GpuField'
import { LoginField } from './LoginField'
import { authOf, exposureOf, vpnFrom, vpnNotes, vpnOut, type Row, type VpnDraft } from './model'
import { VpnFields, VpnUnsupported } from './VpnFields'

export interface InstallChoices { exposure?: string; auth_mode?: string; options?: Row }

/** The "Advanced" section of the install dialog: what `POST /install` accepts besides the secrets. `exposure` is the
    dialog's own reading of the choice (a shortcut outside this section can set it: Install on LAN instead); the
    select follows it, and is its own state until the dialog passes one. */
export function InstallSettings({ preview, name, exposure: given, onChange }: {
  preview: Schemas['InstallPreview']
  name: string
  exposure?: string
  onChange: (c: InstallChoices) => void
}) {
  const auth = authOf(preview.auth)
  const exp = exposureOf(preview.exposure)
  const caps = preview.capabilities ?? []
  const stored = useApi<Schemas['OptionsOut']>(`/api/apps/${preview.app}/options`)
  const id = useId()
  const [mode, setMode] = useState(auth.mode)
  const [own, setOwn] = useState(exp.mode)
  const exposure = given ?? own
  const [gpu, setGpu] = useState<string | null>(null)
  const [vpn, setVpn] = useState<VpnDraft | null>(null)
  const needed = caps.includes('gpu') || caps.includes('vpn')
  // A removed app keeps its options, so a re-install starts from (and can change) the stored ones.
  const storedVpn = stored.data?.options.vpn as Row | undefined
  const storedGpu = typeof stored.data?.options.gpu === 'string' ? stored.data.options.gpu : 'none'
  const vpnDraft = vpn ?? vpnFrom(storedVpn)

  function emit(next: { mode?: string; exposure?: string; gpu?: string; vpn?: VpnDraft }) {
    const m = next.mode ?? mode, x = next.exposure ?? exposure, g = next.gpu ?? gpu ?? storedGpu, v = next.vpn ?? vpnDraft
    const options: Row = {}
    if (caps.includes('gpu') && g !== storedGpu) options.gpu = g
    if (caps.includes('vpn') && (v.enabled || storedVpn?.enabled === true)) options.vpn = vpnOut(v)
    onChange({
      ...(x !== exp.mode && { exposure: x }),
      ...(m !== auth.mode && { auth_mode: m }),
      ...(Object.keys(options).length > 0 && { options }),
    })
  }

  if (needed && stored.data === undefined && !stored.error) return <p aria-busy="true">Loading settings... <Skeleton lines={2} /></p>
  const none = exp.allowed.length < 2 && auth.allowed.length < 2 && !needed && !preview.vpn_unsupported
  return (
    <div className="install-settings">
      {none && <p className="muted">Nothing to choose for this app.</p>}
      {exp.allowed.length > 1 && (
        <Field label="Exposure" id={`${id}-exposure`}>
          <Select value={exposure} options={exp.allowed.map((m) => ({ value: m, label: m }))}
            onChange={(e) => { setOwn(e.target.value); emit({ exposure: e.target.value }) }} />
        </Field>
      )}
      <LoginField name={name} auth={auth} exposure={exposure} mode={mode} installing
        onSet={async (m) => { setMode(m); emit({ mode: m }) }} />
      {caps.includes('gpu') && (
        <GpuField value={gpu ?? storedGpu} modes={stored.data?.gpu_modes} errors={{}} onChange={(v) => { setGpu(v); emit({ gpu: v }) }} />
      )}
      {preview.vpn_unsupported && <VpnUnsupported reason={preview.vpn_unsupported} />}
      {caps.includes('vpn') && (
        <VpnFields value={vpnDraft} stored={stored.data?.options.vpn as Row | undefined} errors={{}}
          notes={vpnNotes(preview.app)} onChange={(v) => { setVpn(v); emit({ vpn: v }) }} />
      )}
    </div>
  )
}

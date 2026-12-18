import { useState } from 'react'
import type { Schemas } from '../../api/client'
import { useApi } from '../../api/useApi'
import { Button } from '../ui/Button'
import { Tabs } from '../ui/Tabs'

type Config = Schemas['AgentConfig']

/** Copies text and says whether it worked; the text stays selectable on screen, so copying is a convenience only. */
function CopyButton({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle')
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setState('copied')
    } catch {
      setState('failed')
    }
  }
  return (
    <>
      <Button size="sm" aria-label={label} onClick={() => void copy()}>Copy</Button>
      {/* mounted before it speaks: a live region that appears with its text is often not announced */}
      <span role="status">
        {state === 'copied' ? 'Copied.' : state === 'failed' ? 'Could not copy; select the text and copy it by hand.' : ''}
      </span>
    </>
  )
}

/** The two commands that install an agent from the hub. They name the agent by id only: no token, no address. */
const installCommands = (id: string): { label: string; text: string }[] => [
  { label: 'Mint its push token on the hub (printed once)', text: `hull observe agent token mint ${id}` },
  { label: 'Write its install bundle on the hub', text: `hull observe agent bundle ${id} --out ./${id}-agent` },
]

/**
 * One agent's rendered Alloy config and install bundle, read from the hub. Every credential in it is a reference to
 * an environment variable on the agent's host (`HULL_INGEST_TOKEN`), never a value, so showing and copying it is safe.
 * The commands above it are what installs the agent: mint a token, then write the bundle and follow its README.
 */
export function AgentConfigPanel({ id, agent }: { id: string; agent: { id: string; name: string } }) {
  const config = useApi<Config>(`/api/observe/agents/${encodeURIComponent(agent.id)}/config`)
  const [picked, setPicked] = useState<string | null>(null)
  const files = config.data?.files ?? []
  const current = files.find((f) => f.name === picked) ?? files.find((f) => f.name === 'config.alloy') ?? files[0]
  const prefix = `${id}-file`

  return (
    <div id={id} className="observe-config">
      <p className="nu-meta muted" role="status">{config.loading ? `Reading the config of ${agent.name}…` : ''}</p>
      {config.error && <p role="alert">{config.error}</p>}
      {config.data && (
        <>
          <p className="nu-meta">
            Pushes to <span className="observe-address">{config.data.ingest_url}</span>. Credentials in these files are
            references to the agent host’s environment file, never values.
          </p>
          <ul className="observe-commands" aria-label={`Install commands for ${agent.name}`}>
            {installCommands(agent.id).map((c) => (
              <li key={c.text}>
                <span className="nu-meta">{c.label}</span>
                <span className="observe-command">
                  <code>{c.text}</code>
                  <CopyButton text={c.text} label={`Copy command: ${c.text}`} />
                </span>
              </li>
            ))}
          </ul>
          {current && (
            <>
              <Tabs label={`Files of ${agent.name}`} idPrefix={prefix} value={current.name} onChange={setPicked}
                tabs={files.map((f) => ({ id: f.name, label: f.name }))} />
              <div role="tabpanel" aria-labelledby={`${prefix}-tab-${current.name}`}>
                <div className="actions row">
                  <span className="nu-meta">{`File mode ${current.mode}`}</span>
                  <CopyButton key={current.name} text={current.content} label={`Copy ${current.name}`} />
                </div>
                <pre className="observe-file" tabIndex={0} aria-label={`${current.name} contents`}>{current.content}</pre>
              </div>
            </>
          )}
        </>
      )}
    </div>
  )
}

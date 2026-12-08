import { Select } from '../../components/ui/Field'

/** The container choice shared by the Logs and Shell tabs; with one container there is nothing to pick. */
export function ContainerPicker({ keys, value, onChange }: { keys: string[]; value: string; onChange: (k: string) => void }) {
  if (keys.length < 2) return null
  return (
    <label className="inline-field">Container
      <Select value={value} options={keys.map((k) => ({ value: k, label: k }))} onChange={(e) => onChange(e.target.value)} />
    </label>
  )
}

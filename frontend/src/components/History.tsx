import type { Version } from '../types'

export default function History({ versions, current, onRestore, onPreview }: {
  versions: Version[]; current: number; onRestore: (v: number) => void; onPreview: (v: number) => void
}) {
  return (
    <div className="panel-body">
      <p className="muted small">Every save is a version, like a commit. Copilot changes are labelled. Calls are tied to the version they ran on.</p>
      <ul className="version-list">
        {[...versions].reverse().map((v) => (
          <li key={v.version} className="card">
            <div className="card-head">
              <strong>v{v.version}</strong>
              <span className={`pill ${v.source === 'copilot' ? 'pill-copilot' : ''}`}>{v.source}</span>
              <span className="grow">{v.message}</span>
            </div>
            <div className="card-body small muted"><span>
              {new Date(v.created_at * 1000).toLocaleString()}
              {v.version === current ? <span className="pill">current</span> : (
                <>
                  {' · '}<button className="link small" onClick={() => onPreview(v.version)}>compare on canvas</button>
                  {' · '}<button className="link small" onClick={() => onRestore(v.version)}>restore</button>
                </>
              )}
            </span></div>
          </li>
        ))}
      </ul>
    </div>
  )
}

import { Link } from 'react-router-dom'
import { track } from '@vercel/analytics'

const RELEASE_BASE = 'https://github.com/CyberMeech/dimsense/releases/download/v0.2.0/'

const DOWNLOAD_URL = `${RELEASE_BASE}DimSense_0.2.0_x64-setup.exe`

const REQUIREMENTS = [
  'Windows 10 or Windows 11 (64-bit)',
  '4GB RAM minimum',
  'No Python or other software required',
]

const STEPS = [
  'Download the installer above',
  'Run DimSense_0.2.0_x64-setup.exe and follow the installer prompts',
  'Open DimSense from your Start menu and upload your first CSV',
]

const INCLUDED = [
  'Full dimensional analysis engine',
  'Automated field scoring and selection',
  'Security Onion direct connection support',
  'Updated quantile-based anomaly detection',
  'Plain English findings summary',
  'Local SQLite database — no cloud storage',
  'Works completely offline',
]

const LINUX_PACKAGES = [
  {
    format: '.deb',
    distros: 'Debian, Ubuntu, Mint, Pop!_OS',
    size: '63.5 MB',
    file: 'DimSense_0.2.0_amd64.deb',
    install: 'sudo apt install ./DimSense_0.2.0_amd64.deb',
  },
  {
    format: '.rpm',
    distros: 'Fedora, RHEL, Rocky, openSUSE',
    size: '63.5 MB',
    file: 'DimSense-0.2.0-1.x86_64.rpm',
    install: 'sudo dnf install ./DimSense-0.2.0-1.x86_64.rpm',
  },
  {
    format: 'AppImage',
    distros: 'Any distro, no install, no root',
    size: '138 MB',
    file: 'DimSense_0.2.0_amd64.AppImage',
    install: 'chmod +x DimSense_0.2.0_amd64.AppImage && ./DimSense_0.2.0_amd64.AppImage',
  },
]

const LINUX_REQUIREMENTS = 'Requires Ubuntu 22.04, Debian 12, Fedora 36, RHEL 9 or newer.'
const CHECKSUMS_URL = `${RELEASE_BASE}SHA256SUMS.txt`

function trackDownload(platform, format, file) {
  track('download', { platform, format, file, version: '0.2.0' })
}

function CodeBlock({ children }) {
  return (
    <pre className="overflow-x-auto rounded-lg border border-border bg-bg px-4 py-3 text-sm text-text-primary font-mono">
      <code>{children}</code>
    </pre>
  )
}

export default function DownloadPage() {
  return (
    <div className="max-w-3xl mx-auto px-6 py-16">
      <div className="text-center">
        <h1 className="text-4xl font-extrabold text-text-primary tracking-tight">
          Download DimSense
        </h1>
        <p className="mt-4 text-lg text-text-secondary">
          Free. Local. No dependencies. Available for Windows and Linux.
        </p>
      </div>

      <h2 className="mt-12 text-xl font-bold text-text-primary">Windows</h2>

      <div className="mt-4 rounded-xl border border-border bg-card p-6">
        <h2 className="text-sm font-semibold text-text-primary uppercase tracking-wide mb-3">
          System Requirements
        </h2>
        <ul className="space-y-2">
          {REQUIREMENTS.map((req) => (
            <li key={req} className="text-sm text-text-secondary flex items-start gap-2">
              <span className="text-accent">•</span>
              {req}
            </li>
          ))}
        </ul>
      </div>

      <div className="mt-8 text-center">
        <a
          href={DOWNLOAD_URL}
          onClick={() => trackDownload('windows', 'exe', 'DimSense_0.2.0_x64-setup.exe')}
          className="inline-flex items-center justify-center rounded-lg bg-accent px-8 py-4 text-base font-semibold text-white hover:bg-accent/90 transition-colors"
        >
          Download for Windows — v0.2.0
        </a>
      </div>

      <div className="mt-12">
        <h2 className="text-xl font-bold text-text-primary mb-6">Installation</h2>
        <ol className="space-y-4">
          {STEPS.map((step, i) => (
            <li key={i} className="flex gap-4">
              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-accent/15 text-accent text-sm font-bold">
                {i + 1}
              </span>
              <p className="text-text-secondary leading-relaxed pt-0.5">{step}</p>
            </li>
          ))}
        </ol>
      </div>

      <h2 className="mt-14 text-xl font-bold text-text-primary">Linux</h2>
      <p className="mt-2 text-sm text-text-secondary">{LINUX_REQUIREMENTS}</p>

      <div className="mt-4 grid grid-cols-1 sm:grid-cols-3 gap-4">
        {LINUX_PACKAGES.map((pkg) => (
          <div key={pkg.file} className="rounded-xl border border-border bg-card p-5 flex flex-col">
            <h3 className="text-base font-semibold text-text-primary">{pkg.format}</h3>
            <p className="mt-1 text-sm text-text-secondary">{pkg.distros}</p>
            <p className="mt-1 text-xs text-text-secondary/70">{pkg.size} · x86_64</p>
            <a
              href={`${RELEASE_BASE}${pkg.file}`}
              onClick={() => trackDownload('linux', pkg.format, pkg.file)}
              className="mt-4 inline-flex items-center justify-center rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-white hover:bg-accent/90 transition-colors"
            >
              Download {pkg.format}
            </a>
          </div>
        ))}
      </div>

      <div className="mt-6 rounded-xl border border-border bg-card p-6">
        <h2 className="text-sm font-semibold text-text-primary uppercase tracking-wide mb-4">
          Install
        </h2>
        <div className="space-y-4">
          {LINUX_PACKAGES.map((pkg) => (
            <div key={pkg.file}>
              <p className="text-xs text-text-secondary mb-1.5">{pkg.distros}</p>
              <CodeBlock>{pkg.install}</CodeBlock>
            </div>
          ))}
        </div>
      </div>

      <div className="mt-6 rounded-xl border border-border bg-card p-6">
        <h2 className="text-sm font-semibold text-text-primary uppercase tracking-wide mb-3">
          Verify
        </h2>
        <p className="text-sm text-text-secondary leading-relaxed">
          Linux packages are not code signed. Verify the checksum before
          installing. Download{' '}
          <a href={CHECKSUMS_URL} className="text-accent hover:text-accent/80 font-medium">
            SHA256SUMS.txt
          </a>{' '}
          into the same folder as the package, then run:
        </p>
        <div className="mt-3">
          <CodeBlock>sha256sum -c SHA256SUMS.txt</CodeBlock>
        </div>
      </div>

      <div className="mt-12 rounded-xl border border-border bg-card p-6">
        <h2 className="text-sm font-semibold text-text-primary uppercase tracking-wide mb-3">
          What's Included
        </h2>
        <ul className="space-y-2">
          {INCLUDED.map((item) => (
            <li key={item} className="text-sm text-text-secondary flex items-start gap-2">
              <span className="text-success">✓</span>
              {item}
            </li>
          ))}
        </ul>
      </div>

      <div className="mt-12 text-center border-t border-border pt-10">
        <h2 className="text-lg font-bold text-text-primary mb-2">
          Also available — Try Online
        </h2>
        <p className="text-text-secondary leading-relaxed">
          Not ready to install? Try the online demo with synthetic test data
          at{' '}
          <Link to="/demo" className="text-accent hover:text-accent/80 font-medium">
            dimsense.io/demo
          </Link>
          . Do not upload real sensitive logs to the online version.
        </p>
      </div>
    </div>
  )
}

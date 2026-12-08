#!/usr/bin/env node
'use strict';

/**
 * @jlbadano/ig-mcp — thin Node launcher for the Python Instagram MCP server.
 *
 * Resolves/bootstraps `uvx`, then runs the Python package over stdio (or whatever
 * MCP_TRANSPORT the env configures). Ships the Python sources in this npm
 * package so `npx -y @jlbadano/ig-mcp` works before/without a separate PyPI
 * publish; optional overrides pin a PyPI/git/local spec.
 *
 * MCP clients:
 *   { "command": "npx", "args": ["-y", "@jlbadano/ig-mcp"], "env": { ... } }
 */

const { spawnSync, spawn, execFileSync } = require('child_process');
const { existsSync } = require('fs');
const path = require('path');
const os = require('os');

const { version: PKG_VERSION, name: PKG_NAME } = require('../package.json');
const HOME_BIN = path.join(os.homedir(), '.local', 'bin');
const CARGO_BIN = path.join(os.homedir(), '.cargo', 'bin');
const UVX_NAME = process.platform === 'win32' ? 'uvx.exe' : 'uvx';
const PACKAGE_ROOT = path.resolve(__dirname, '..');
const PYTHON_SCRIPT = 'ig-mcp';

function log(msg) {
  process.stderr.write(`[${PKG_NAME}] ${msg}\n`);
}

function findUvx() {
  for (const dir of [HOME_BIN, CARGO_BIN]) {
    const candidate = path.join(dir, UVX_NAME);
    if (existsSync(candidate)) return candidate;
  }

  const which = process.platform === 'win32' ? 'where' : 'which';
  const result = spawnSync(which, ['uvx'], { encoding: 'utf8' });
  if (result.status === 0) {
    return result.stdout.trim().split(/\r?\n/)[0].trim();
  }
  return null;
}

function fetchSync(url) {
  const script = `
const https = require('https');
function get(u) {
  https.get(u, (r) => {
    if (r.statusCode >= 300 && r.statusCode < 400 && r.headers.location) {
      return get(r.headers.location);
    }
    let data = '';
    r.on('data', (c) => { data += c; });
    r.on('end', () => { process.stdout.write(data); });
  }).on('error', (e) => { process.stderr.write(e.message); process.exit(1); });
}
get(${JSON.stringify(url)});
`;
  return execFileSync(process.execPath, ['--eval', script], {
    encoding: 'utf8',
    timeout: 60_000,
  });
}

function bootstrapUv() {
  log('uv not found — installing (one-time setup)...');

  if (process.platform === 'win32') {
    const result = spawnSync(
      'powershell',
      ['-NoProfile', '-Command', 'irm https://astral.sh/uv/install.ps1 | iex'],
      { stdio: ['ignore', 'ignore', 'inherit'] }
    );
    if (result.status !== 0) throw new Error('uv Windows install failed');
    return;
  }

  const hasCurl = spawnSync('curl', ['--version'], { encoding: 'utf8' }).status === 0;
  let installScript;
  if (hasCurl) {
    const result = spawnSync(
      'sh',
      ['-c', 'curl -LsSf https://astral.sh/uv/install.sh'],
      { encoding: 'utf8', timeout: 60_000 }
    );
    if (result.status !== 0) throw new Error('Failed to download uv installer');
    installScript = result.stdout;
  } else {
    installScript = fetchSync('https://astral.sh/uv/install.sh');
  }

  const result = spawnSync('sh', ['-s', '--', '--no-modify-path'], {
    input: installScript,
    stdio: ['pipe', 'ignore', 'inherit'],
  });
  if (result.status !== 0) {
    throw new Error('uv installer exited with ' + result.status);
  }
}

/**
 * Build uvx argv for launching the Python MCP server.
 *
 * Override with IG_MCP_PYTHON_PACKAGE:
 *   - local/git URL → `uvx --from <value> ig-mcp`
 *   - package spec (e.g. ig-mcp==1.0.0) → `uvx <spec>`
 */
function resolveUvxArgs(extraArgs) {
  const override = process.env.IG_MCP_PYTHON_PACKAGE;
  if (override) {
    const looksLikeSource =
      override.startsWith('git+') ||
      override.startsWith('.') ||
      override.startsWith('/') ||
      override.includes('://') ||
      override.endsWith('.git');
    if (looksLikeSource) {
      return ['--from', override, PYTHON_SCRIPT, ...extraArgs];
    }
    return [override, ...extraArgs];
  }

  if (existsSync(path.join(PACKAGE_ROOT, 'setup.py'))) {
    // Prefer the Python tree shipped inside this npm package (works pre-PyPI).
    return ['--from', PACKAGE_ROOT, PYTHON_SCRIPT, ...extraArgs];
  }

  // Fallback when the tarball was published without sources.
  return [`ig-mcp==${PKG_VERSION}`, ...extraArgs];
}

function printHelp() {
  process.stdout.write(
    `${PKG_NAME} ${PKG_VERSION}\n` +
      '\n' +
      'Thin npm wrapper that launches the Python Instagram MCP server via uvx.\n' +
      'Intended for MCP clients:\n' +
      '\n' +
      '  { "command": "npx", "args": ["-y", "@jlbadano/ig-mcp"] }\n' +
      '\n' +
      'Requires Node.js 18+. Uses Astral uv/uvx to run the Python package;\n' +
      'uv is bootstrapped automatically on first run if missing.\n' +
      '\n' +
      'Environment:\n' +
      '  IG_MCP_PYTHON_PACKAGE  Override Python source/spec (path, git+URL, or PyPI spec)\n' +
      '  INSTAGRAM_* / FACEBOOK_* / MCP_*  Passed through to the Python server\n' +
      '\n' +
      'Flags:\n' +
      '  -v, --version  Print wrapper version\n' +
      '  -h, --help     Show this message\n'
  );
}

function main() {
  const argv = process.argv.slice(2);
  if (argv.includes('--version') || argv.includes('-v')) {
    process.stdout.write(PKG_VERSION + '\n');
    process.exit(0);
  }
  if (argv.includes('--help') || argv.includes('-h')) {
    printHelp();
    process.exit(0);
  }

  let uvx = findUvx();
  if (!uvx) {
    try {
      bootstrapUv();
    } catch (err) {
      log('Failed to install uv: ' + err.message);
      log('Install uv manually: https://docs.astral.sh/uv/getting-started/installation/');
      process.exit(1);
    }
    uvx = findUvx();
    if (!uvx) {
      log('uvx still not found after install — open a new terminal or add ~/.local/bin to PATH.');
      process.exit(1);
    }
    log('uv installed at ' + uvx);
  }

  const uvxArgs = resolveUvxArgs(argv);
  const child = spawn(uvx, uvxArgs, {
    stdio: 'inherit',
    shell: false,
    env: process.env,
  });

  child.on('error', (err) => {
    log('spawn error: ' + err.message);
    process.exit(1);
  });

  child.on('close', (code, signal) => {
    if (signal) {
      try {
        process.kill(process.pid, signal);
      } catch (_) {
        // fall through
      }
      setTimeout(() => process.exit(1), 500).unref();
    } else {
      process.exit(code ?? 0);
    }
  });
}

main();

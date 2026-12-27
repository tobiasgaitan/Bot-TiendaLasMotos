#!/usr/bin/env node
// GSD Guardrails CLI — Internal tool
// Sync: package.json (name & version)

"use strict";

const { execSync, spawnSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const pkg = require("../package.json");
const VERSION = pkg.version;
const PACKAGE_NAME = pkg.name;

// ─── ANSI Colors ─────────────────────────────────────────────────────────────
const C = {
  reset: "\x1b[0m",
  bold: "\x1b[1m",
  red: "\x1b[31m",
  green: "\x1b[32m",
  yellow: "\x1b[33m",
  blue: "\x1b[34m",
  cyan: "\x1b[36m",
  gray: "\x1b[90m",
};

function log(msg) { process.stdout.write(msg + "\n"); }
function ok(msg)  { log(`${C.green}✓${C.reset} ${msg}`); }
function err(msg) { log(`${C.red}✗${C.reset} ${msg}`); }
function warn(msg){ log(`${C.yellow}⚠${C.reset} ${msg}`); }
function info(msg){ log(`${C.cyan}ℹ${C.reset} ${msg}`); }
function header(msg) {
  log(`\n${C.bold}${C.blue}━━━ ${msg} ━━━${C.reset}`);
}

// ─── Utils ────────────────────────────────────────────────────────────────────
function run(cmd, opts = {}) {
  try {
    return execSync(cmd, { encoding: "utf8", stdio: "pipe", ...opts });
  } catch (e) {
    return null;
  }
}

function findProjectRoot() {
  let dir = process.cwd();
  while (dir !== path.dirname(dir)) {
    if (fs.existsSync(path.join(dir, ".npmrc")) || fs.existsSync(path.join(dir, ".planning"))) {
      return dir;
    }
    dir = path.dirname(dir);
  }
  return process.cwd();
}

// ─── Commands ─────────────────────────────────────────────────────────────────

/**
 * eval — Coherence score evaluator (BOT-CERTIFICACION-VIGENTE-001 F2).
 *
 * Contabilidad única y fail-closed:
 * - Denominador = items recolectados por `pytest --collect-only -q`
 *   (líneas tests/ + scripts/; debe cerrar con "N tests collected").
 * - passed/failed/errors/skipped/xfailed/xpassed = resumen de pytest del run real.
 * - Subtests: se declaran APARTE (pytest los reporta en el resumen, pero
 *   `--collect-only` no los cuenta como items; JUnit los suma en testsuite@tests).
 *   NO se comparan contra el denominador ni se suman a passed.
 * - Conservación fail-closed:
 *   passed + failed + errors + skipped + xfailed + xpassed + deselected == collected.
 * - Gate duro: failed + errors == 0, collected > 0, conservación exacta,
 *   SHA de HEAD válido y pytest exit 0.
 * - Score = passed / collected (skips incluidos). El umbral 0.900 NO es un
 *   "Score informativo": es un guard contra exceso de skips (presupuesto <=10%).
 */
const EVAL_SKIP_GUARD_THRESHOLD = 0.9;

function stripAnsi(text) {
  return String(text || "").replace(/\x1b\[[0-9;]*m/g, "");
}

function parseIntOrZero(match) {
  return match ? parseInt(match[1], 10) : 0;
}

function parsePytestSummary(stdout) {
  const clean = stripAnsi(stdout);
  const lines = clean.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  let summaryLine = "";
  for (let i = lines.length - 1; i >= 0; i--) {
    const candidate = lines[i];
    if (
      /(?:^|\s)\d+\s+(?:passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b/.test(candidate) ||
      /\d+\s+subtests?\s+(?:passed|failed)\b/.test(candidate)
    ) {
      summaryLine = candidate;
      break;
    }
  }
  if (!summaryLine) return null;
  const subtestsPassed = parseIntOrZero(summaryLine.match(/(\d+)\s+subtests?\s+passed\b/));
  const subtestsFailed = parseIntOrZero(summaryLine.match(/(\d+)\s+subtests?\s+failed\b/));
  const rest = summaryLine.replace(/\d+\s+subtests?\s+(?:passed|failed)\b/g, "");
  return {
    passed: parseIntOrZero(rest.match(/(\d+)\s+passed\b/)),
    failed: parseIntOrZero(rest.match(/(\d+)\s+failed\b/)),
    errors: parseIntOrZero(rest.match(/(\d+)\s+errors?\b/)),
    skipped: parseIntOrZero(rest.match(/(\d+)\s+skipped\b/)),
    xfailed: parseIntOrZero(rest.match(/(\d+)\s+xfailed\b/)),
    xpassed: parseIntOrZero(rest.match(/(\d+)\s+xpassed\b/)),
    deselected: parseIntOrZero(rest.match(/(\d+)\s+deselected\b/)),
    subtestsPassed,
    subtestsFailed,
    summaryLine,
  };
}

function parseCollected(stdout) {
  const clean = stripAnsi(stdout);
  let tests = 0;
  let scripts = 0;
  for (const rawLine of clean.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (line.startsWith("tests/")) tests++;
    else if (line.startsWith("scripts/")) scripts++;
  }
  const declaredMatch = clean.match(/(\d+)\s+tests?\s+collected\b/);
  return {
    tests,
    scripts,
    total: tests + scripts,
    declared: declaredMatch ? parseInt(declaredMatch[1], 10) : null,
  };
}

function parseJunitXml(filePath) {
  try {
    const xml = fs.readFileSync(filePath, "utf8");
    const suite = xml.match(/<testsuite\b[^>]*>/);
    if (!suite) return null;
    const attr = (name) => {
      const m = suite[0].match(new RegExp(`${name}="(\\d+)"`));
      return m ? parseInt(m[1], 10) : null;
    };
    return {
      tests: attr("tests"),
      failures: attr("failures"),
      errors: attr("errors"),
      skipped: attr("skipped"),
      testcases: (xml.match(/<testcase\b/g) || []).length,
    };
  } catch (_err) {
    return null;
  }
}

function cmdEval() {
  header("GSD EVAL — Coherence Score Gate");

  const root = findProjectRoot();
  info(`Project root: ${root}`);

  const headRaw = run("git rev-parse HEAD", { cwd: root, encoding: "utf8", stdio: "pipe" });
  const sha = (headRaw || "").trim();
  const shaOk = /^[0-9a-f]{40}$/.test(sha);

  // 1) Denominador canónico: inventario de --collect-only.
  const collectResult = spawnSync("uv", ["run", "pytest", "--collect-only", "-q"], {
    cwd: root,
    encoding: "utf8",
    stdio: "pipe",
  });
  const collected = parseCollected(collectResult.stdout || "");

  // 2) Run real de pytest con JUnit XML como evidencia cruda.
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "agent-cli-eval-"));
  const junitPath = path.join(tmpDir, "junit.xml");
  let result = { status: null, stdout: "", stderr: "", error: "no ejecutado" };
  let summary = null;
  let junit = null;
  try {
    result = spawnSync(
      "uv",
      ["run", "pytest", "--tb=no", "-q", "-rs", `--junitxml=${junitPath}`],
      { cwd: root, encoding: "utf8", stdio: "pipe" }
    );
    const stdout = (result.stdout || "").trim();
    const stderr = (result.stderr || "").trim();
    if (stdout) log(stdout);
    if (stderr && result.status !== 0) log(`${C.gray}${stderr}${C.reset}`);
    summary = parsePytestSummary(result.stdout || "");
    junit = parseJunitXml(junitPath);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }

  const s = summary || {
    passed: 0,
    failed: 0,
    errors: 0,
    skipped: 0,
    xfailed: 0,
    xpassed: 0,
    deselected: 0,
    subtestsPassed: 0,
    subtestsFailed: 0,
    summaryLine: "",
  };
  const collectedOk =
    collectResult.status === 0 &&
    collected.total > 0 &&
    collected.declared !== null &&
    collected.declared === collected.total;
  const outcomeTotal =
    s.passed + s.failed + s.errors + s.skipped + s.xfailed + s.xpassed + s.deselected;
  const conserved = collected.total > 0 && outcomeTotal === collected.total;
  const total = collected.total;
  const score = total > 0 ? s.passed / total : 0;
  const scoreStr = score.toFixed(3);
  const skipGuardOk = score >= EVAL_SKIP_GUARD_THRESHOLD;

  const failures = [];
  if (!shaOk) failures.push("SHA de HEAD inválido o git rev-parse HEAD falló");
  if (collectResult.error) failures.push(`--collect-only no ejecutó: ${collectResult.error.message}`);
  if (collectResult.status !== 0) failures.push(`pytest --collect-only exit ${collectResult.status}`);
  if (collected.total === 0) failures.push("colección vacía (collected == 0)");
  if (collected.declared === null) {
    failures.push("no se pudo leer 'N tests collected' de --collect-only");
  } else if (collected.declared !== collected.total) {
    failures.push(
      `--collect-only declaró ${collected.declared} pero se contaron ${collected.total} (tests/ + scripts/)`
    );
  }
  if (result.error) failures.push(`pytest no ejecutó: ${result.error.message}`);
  if (result.status !== 0) failures.push(`pytest exit ${result.status}`);
  if (!summary) failures.push("no se pudo parsear el resumen de pytest");
  if (summary && s.failed + s.errors > 0) {
    failures.push(`failed+errors=${s.failed + s.errors} (gate duro exige 0)`);
  }
  if (summary && !conserved) {
    failures.push(
      `conservación rota: ${s.passed}+${s.failed}+${s.errors}+${s.skipped}+${s.xfailed}+${s.xpassed}+${s.deselected}=${outcomeTotal} != collected ${total}`
    );
  }
  if (!junit) failures.push("JUnit XML ausente o ilegible");
  if (summary && total > 0 && s.failed + s.errors === 0 && !skipGuardOk) {
    failures.push(
      `Score ${scoreStr} < ${EVAL_SKIP_GUARD_THRESHOLD.toFixed(3)} (guard contra exceso de skips)`
    );
  }

  log("");
  log(`${C.bold}━━━ EVAL REPORT ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${C.reset}`);
  log(`  Commit SHA       : ${shaOk ? sha : "UNKNOWN"}`);
  log(
    `  Tests collected  : ${collected.total} (${collected.tests} tests/ + ${collected.scripts} scripts/)`
  );
  log(`  Tests passed     : ${C.green}${s.passed}${C.reset}`);
  log(
    `  Tests failed     : ${s.failed > 0 ? C.red : C.green}${s.failed}${C.reset}`
  );
  log(`  Tests errors     : ${s.errors > 0 ? C.red : C.green}${s.errors}${C.reset}`);
  log(`  Tests skipped    : ${s.skipped}`);
  log(`  Tests xfailed    : ${s.xfailed}`);
  log(`  Tests xpassed    : ${s.xpassed}`);
  log(
    `  Subtests passed  : ${s.subtestsPassed} (aparte; no suman al denominador)`
  );
  log(`  Subtests failed  : ${s.subtestsFailed} (aparte)`);
  log(
    `  Conservation     : ${s.passed}+${s.failed}+${s.errors}+${s.skipped}+${s.xfailed}+${s.xpassed}+${s.deselected} = ${outcomeTotal} vs collected ${total} → ${conserved ? "OK" : "FAIL"}`
  );
  if (junit) {
    log(
      `  JUnit raw        : tests=${junit.tests} testcases=${junit.testcases} failures=${junit.failures} errors=${junit.errors} skipped=${junit.skipped} (tests incluye subtests; NO es denominador)`
    );
  }
  log(
    `  Score            : ${skipGuardOk ? C.green : C.red}${scoreStr}${C.reset} = ${s.passed}/${total} (skips incluidos; guard contra exceso de skips: >= ${EVAL_SKIP_GUARD_THRESHOLD.toFixed(3)})`
  );
  log(
    `  Hard gate        : failed=${s.failed} errors=${s.errors} (exigido 0); collected>0; conservación exacta`
  );
  log(`${C.bold}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${C.reset}`);

  if (failures.length === 0) {
    ok(
      `GATE PASSED — SHA ${sha}; ${s.passed}/${total} PASSED, 0 failed, 0 errors, ${s.skipped} skipped, ${s.subtestsPassed} subtests passed; Score ${scoreStr} >= ${EVAL_SKIP_GUARD_THRESHOLD.toFixed(3)} (skip guard) — DEPLOY AUTHORIZED ✅`
    );
    process.exit(0);
  } else {
    err(`GATE FAILED — ${failures.length} incumplimiento(s) ⛔`);
    for (const reason of failures) err(`  - ${reason}`);
    err("Resuelve los fallos antes de ejecutar npm publish o git push.");
    process.exit(1);
  }
}

/**
 * scaffold --check — Verifica la integridad de la estructura del proyecto.
 */
function cmdScaffold(args) {
  header("GSD SCAFFOLD — Structure Integrity Check");

  const root = findProjectRoot();
  const required = [
    ".npmrc",
    ".planning/STATE.md",
    ".planning/ROADMAP.md",
    "bin/agent-cli.js",
    "package.json",
    "app",
  ];

  let allOk = true;
  for (const f of required) {
    const fullPath = path.join(root, f);
    const exists = fs.existsSync(fullPath);
    if (exists) {
      ok(f);
    } else {
      err(`MISSING: ${f}`);
      allOk = false;
    }
  }

  log("");
  if (allOk) {
    ok("Scaffold integrity: PASS ✅");
    process.exit(0);
  } else {
    err("Scaffold integrity: FAIL ⛔ — Anomalía de Estructura detectada.");
    process.exit(1);
  }
}

/**
 * workflow start [id] — Registra inicio de flujo de trabajo GSD.
 */
function cmdWorkflow(args) {
  header("GSD WORKFLOW");
  const subCmd = args[0];
  const ticketId = args[1] || "UNKNOWN";

  if (subCmd === "start") {
    const ts = new Date().toISOString();
    info(`Workflow iniciado: ${ticketId} @ ${ts}`);
    ok(`Flujo GSD registrado. Ticket: ${C.bold}${ticketId}${C.reset}`);
    info("Recuerda: cada cambio quirúrgico debe ser commiteado atómicamente.");
    process.exit(0);
  } else {
    warn(`Subcomando desconocido: ${subCmd}. Uso: agent-cli workflow start [ticket_id]`);
    process.exit(1);
  }
}

/**
 * observability --live — Monitor de persistencia activo.
 */
function cmdObservability(args) {
  header("GSD OBSERVABILITY");
  const live = args.includes("--live");

  if (live) {
    info("Modo live activado. Monitoreando logs de persistencia...");
    info("(En producción, conecta a Cloud Logging. En local, tail app/logs si existe.)");

    const root = findProjectRoot();
    const logPaths = [
      path.join(root, "app", "logs", "app.log"),
      path.join(root, "logs", "app.log"),
    ];

    let found = false;
    for (const lp of logPaths) {
      if (fs.existsSync(lp)) {
        info(`Siguiendo: ${lp}`);
        spawnSync("tail", ["-f", lp], { stdio: "inherit" });
        found = true;
        break;
      }
    }

    if (!found) {
      warn("No se encontró archivo de log local. En Cloud Run: gcloud logging tail --project=<PROJECT_ID>");
      process.exit(0);
    }
  } else {
    info("Uso: agent-cli observability --live");
    process.exit(0);
  }
}

/**
 * deploy — Deploy a entorno beta via uvx google-agents-cli.
 */
function cmdDeploy(args) {
  header("GSD DEPLOY — Beta Environment");
  warn("Este comando activa el pipeline de despliegue beta.");
  info("Delegando a GitHub Actions (beta branch push)...");

  const branch = run("git rev-parse --abbrev-ref HEAD", {}).trim();
  if (branch !== "beta") {
    err(`Estás en rama '${branch}'. El deploy beta requiere estar en rama 'beta'.`);
    process.exit(1);
  }

  info("Ejecutando: git push origin beta");
  const result = spawnSync("git", ["push", "origin", "beta"], { stdio: "inherit" });
  if (result.status === 0) {
    ok("Push a beta exitoso. GitHub Actions iniciará el despliegue.");
  } else {
    err("Fallo en git push. Revisa credenciales y estado del repositorio.");
    process.exit(1);
  }
}

/**
 * publish — Registra versión en el catálogo (requiere aprobación de Tobias).
 */
function cmdPublish(args) {
  header("GSD PUBLISH — Register Version in Catalog");
  warn("MANDATO: npm publish solo es legal tras eval score ≥ 0.9 y aprobación de Tobias.");
  info("Ejecutando npm publish al registro de GitHub Packages...");

  const result = spawnSync("npm", ["publish", "--access=restricted"], {
    stdio: "inherit",
    env: process.env,
  });

  if (result.status === 0) {
    ok(`${PACKAGE_NAME}@${VERSION} publicado en GitHub Packages ✅`);
  } else {
    err("npm publish falló. Verifica NPM_TOKEN y permisos write:packages.");
    process.exit(1);
  }
}

/**
 * --version / -v
 */
function cmdVersion() {
  log(`${PACKAGE_NAME} v${VERSION}`);
  process.exit(0);
}

/**
 * --help / -h
 */
function cmdHelp() {
  log(`
${C.bold}${C.cyan}${PACKAGE_NAME}${C.reset} v${VERSION}
${C.gray}Internal GSD Guardrails CLI — Tobias Gaitan${C.reset}

${C.bold}COMMANDS:${C.reset}
  eval                  Run pytest and calculate coherence score (threshold: 0.9)
  scaffold [--check]    Verify project structure integrity
  workflow start <id>   Register GSD workflow start for a ticket
  observability [--live] Monitor persistence layer logs
  deploy                Push to beta branch (triggers CI/CD)
  publish               Publish package to GitHub Packages (requires eval ≥ 0.9)

${C.bold}FLAGS:${C.reset}
  --version, -v         Show version
  --help, -h            Show this help

${C.bold}EXAMPLES:${C.reset}
  npx ${PACKAGE_NAME} eval
  npx ${PACKAGE_NAME} scaffold --check
  npx ${PACKAGE_NAME} workflow start BOT-STRUC-765
`);
  process.exit(0);
}

// ─── Router ───────────────────────────────────────────────────────────────────
const [,, cmd, ...rest] = process.argv;

switch (cmd) {
  case "eval":          cmdEval();               break;
  case "scaffold":      cmdScaffold(rest);        break;
  case "workflow":      cmdWorkflow(rest);         break;
  case "observability": cmdObservability(rest);    break;
  case "deploy":        cmdDeploy(rest);           break;
  case "publish":       cmdPublish(rest);          break;
  case "--version":
  case "-v":            cmdVersion();              break;
  case "--help":
  case "-h":
  case undefined:       cmdHelp();                 break;
  default:
    err(`Comando desconocido: '${cmd}'`);
    cmdHelp();
    process.exit(1);
}

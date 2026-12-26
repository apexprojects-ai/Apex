#!/usr/bin/env node
"use strict";

// Exposes the stockfish.js 19 WASM build as a plain UCI subprocess.
const path = require("path");
const readline = require("readline");

const enginePath = path.resolve(
  process.argv[2] || path.join(__dirname, "stockfish-19-lite-single.js")
);

try {
  process.chdir(path.dirname(enginePath));
} catch (err) {
  // Keep the original cwd; the engine locates its wasm relative to itself.
}

let engine;
try {
  const factory = require(enginePath);
  engine = factory();
} catch (err) {
  process.stderr.write(
    "[sf19-bridge] failed to load engine: " + (err && err.stack || err) + "\n"
  );
  process.exit(1);
}

engine.listener = (line) => {
  if (line === undefined || line === null) return;
  process.stdout.write(String(line) + "\n");
};

let quitting = false;
const rl = readline.createInterface({
  input: process.stdin,
  crlfDelay: Infinity,
});

rl.on("line", (line) => {
  if (quitting) return;
  if (line.trim() === "quit") {
    quitting = true;
    try {
      engine.processCommand("quit");
    } catch (err) {}
    try {
      rl.close();
    } catch (err) {}
    setTimeout(() => process.exit(0), 30);
    return;
  }
  try {
    engine.processCommand(line);
  } catch (err) {
    process.stderr.write(
      "[sf19-bridge] command error: " + (err && err.stack || err) + "\n"
    );
  }
});

rl.on("close", () => {
  if (quitting) return;
  quitting = true;
  try {
    engine.processCommand("quit");
  } catch (err) {}
  setTimeout(() => process.exit(0), 30);
});

// 站点自带加密函数 jsencrypt(DES + 大写Hex) 的常驻签名进程
// 由 hnu_seat.py 自动拉起，从 stdin 读挑战码，向 stdout 写签名结果。
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const readline = require('readline');

const src = fs.readFileSync(path.join(__dirname, 'lib', 'base3jm.js'), 'utf8');

const sandbox = {
  console,
  atob: (s) => Buffer.from(String(s), 'base64').toString('binary'),
  btoa: (s) => Buffer.from(String(s), 'binary').toString('base64'),
  navigator: { userAgent: 'node' },
  document: {
    createElement: () => ({ style: {}, setAttribute: () => {} }),
    documentElement: { style: {} },
    getElementsByTagName: () => [],
  },
};
sandbox.window = sandbox;
sandbox.self = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

try {
  vm.runInContext(src, sandbox, { filename: 'base3jm.js' });
} catch (e) {
  process.stderr.write('[signer] 加载加密库失败: ' + e.message + '\n');
}

if (typeof sandbox.jsencrypt !== 'function') {
  process.stderr.write('[signer] 未找到 jsencrypt，将以明文模式工作\n');
}

process.stdout.write('READY\n');

readline.createInterface({ input: process.stdin }).on('line', (line) => {
  const s = line.trim();
  if (!s) return;
  try {
    process.stdout.write((typeof sandbox.jsencrypt === 'function' ? sandbox.jsencrypt(s) : s) + '\n');
  } catch (e) {
    process.stdout.write(s + '\n');
  }
});

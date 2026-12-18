const { spawnSync } = require('child_process');

const exe = 'D:\\EEL-SXSEditor\\{app}\\SXSEditor.exe';
const cwd = 'D:\\EEL-SXSEditor\\{app}';
const pitches = [60, 60, 67, 67, 69, 69, 67, 65, 65, 64, 64, 62, 62, 60];
const lyrics = ['一', '闪', '一', '闪', '亮', '晶', '晶', '满', '天', '都', '是', '小', '星', '星'];
const notes = pitches.map((pitch, i) => ({
  pitch,
  start: i,
  duration: i === pitches.length - 1 ? 2 : 1,
  lyric: lyrics[i],
}));
const out = 'D:\\EEL-RVC\\songs\\xiaoxingxing-svs.wav';
const args = ['--cli', 'synth', '--out', out, '--steps', '32', '--bpm', '90',
              '--notes', JSON.stringify(notes)];
const res = spawnSync(exe, args, { cwd, encoding: 'utf8', timeout: 600000 });
process.stdout.write(res.stdout || '');
process.stderr.write(res.stderr || '');
console.log('exit', res.status, 'error', res.error && String(res.error));

// Render docs/assets/architecture.html to architecture.gif. Needs playwright and ffmpeg on the machine:
//   node scripts/render_architecture.cjs
const {execFileSync} = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright')

const FPS = 10
const assets = path.join(__dirname, '..', 'docs', 'assets')

async function main() {
  const frames = fs.mkdtempSync(path.join(os.tmpdir(), 'architecture-'))
  const browser = await chromium.launch()
  try {
    const page = await browser.newPage({viewport: {width: 1200, height: 660}, deviceScaleFactor: 1.5})
    await page.goto(pathToFileURL(path.join(assets, 'architecture.html')) + '#still')
    const count = Math.round(await page.evaluate(() => DURATION) * FPS)
    for (let i = 0; i < count; i++) {
      await page.evaluate(t => draw(t), i / FPS + 1e-6)
      await page.screenshot({path: path.join(frames, `${String(i).padStart(4, '0')}.png`)})
    }
    execFileSync('ffmpeg', ['-y', '-loglevel', 'error', '-framerate', String(FPS), '-i', path.join(frames, '%04d.png'),
      '-filter_complex', 'split[a][b];[a]palettegen=max_colors=64:stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle',
      '-loop', '0', path.join(assets, 'architecture.gif')], {stdio: 'inherit'})
  } finally {
    await browser.close()
    fs.rmSync(frames, {recursive: true})
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })

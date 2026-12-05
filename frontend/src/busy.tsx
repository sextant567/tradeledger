import { useEffect, useState, useSyncExternalStore } from 'react'

// 等数（12-05 晚上换的，换掉同一天早上的骨架屏：框一进来就画、灰条晚 0.15 秒才出，r76s 上多数 0.05–0.35 秒就取到了，
// 常常只闪一下空框；交易日志先后取账户、页头、统计，每段骨架重画一次）。现在等数的地方不画东西，内容区顶上走一条细线（BusyLine）：
// 0.2 秒内取到的什么都不出；几段接着取是同一条线，挂着的 Wait 一个接一个，线不断；都取到了线走满、淡掉。线和数到了淡入的卡片在 styles.css 的 .busy-line

let waiting = 0
const listeners = new Set<() => void>()
const listen = (f: () => void) => {
  listeners.add(f)
  return () => { listeners.delete(f) }
}
const busy = () => waiting > 0

/** 挂着的时候顶上的线在走 */
function useBusy() {
  useEffect(() => {
    waiting += 1
    listeners.forEach((f) => f())
    return () => {
      waiting -= 1
      listeners.forEach((f) => f())
    }
  }, [])
}

/** 等数的地方：不画东西。h 是要空出来的高（图、卡片里的一段），数到了不挤动下面的 */
export function Wait({ h }: { h?: number }) {
  useBusy()
  return <div className="busy-wait" style={h ? { height: h } : undefined} role="status" aria-label="加载中" />
}

/** 内容区顶上的细线（App 里一条）：等了 0.2 秒还没取到才出；取到了停 0.08 秒再收（下一段接着取的话不断），走满、淡掉 */
export function BusyLine() {
  const on = useSyncExternalStore(listen, busy)
  const [phase, setPhase] = useState<'off' | 'run' | 'done'>('off')
  useEffect(() => {
    if (on && phase !== 'run') {
      const t = setTimeout(() => setPhase('run'), phase === 'off' ? 200 : 0)
      return () => clearTimeout(t)
    }
    if (!on && phase !== 'off') {
      const t = setTimeout(() => setPhase(phase === 'run' ? 'done' : 'off'), phase === 'run' ? 80 : 500)
      return () => clearTimeout(t)
    }
  }, [on, phase])
  return <div className={'busy-line' + (phase === 'off' ? '' : ` ${phase}`)} aria-hidden />
}

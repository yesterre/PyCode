const paths = {
grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
folder:'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M3 10h18',
graph:'M12 3l3 1.7v3.6L12 10 9 8.3V4.7z M5 14l3 1.7v3.6L5 21l-3-1.7v-3.6z M19 14l3 1.7v3.6L19 21l-3-1.7v-3.6z M12 10v2M5 14v-2h14v2',
history:'M3 11a9 9 0 1 1 2.5 7M3 5v6h6 M12 7v5l3 2',
layers:'M12 2 2 7l10 5 10-5z M2 12l10 5 10-5M2 17l10 5 10-5',
plus:'M5 12h14M12 5v14',right:'m9 6 6 6-6 6',down:'m6 9 6 6 6-6',close:'M6 6l12 12M18 6 6 18',
sidebar:'M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2M9 4v16',
moon:'M20.5 14a9 9 0 0 1-11-11A9.3 9.3 0 1 0 20.5 14Z',
sun:'M12 7a5 5 0 1 0 0 10 5 5 0 1 0 0-10M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',
help:'M12 22a10 10 0 1 0 0-20 10 10 0 1 0 0 20M9 9a3 3 0 1 1 4.5 2.6Q12 12.5 12 14M12 17h.01',
signout:'M10 4H5Q3 4 3 6v12q0 2 2 2h5M9 12h12m-5-5 5 5-5 5',
branch:'M6 3v12m0 0a3 3 0 1 0 0 6 3 3 0 1 0 0-6M18 3a3 3 0 1 0 0 6 3 3 0 1 0 0-6M18 9q0 9-9 9',
commit:'M2 12h5m10 0h5M12 7a5 5 0 1 0 0 10 5 5 0 1 0 0-10',
file:'M6 2h8l5 5v13q0 2-2 2H6q-2 0-2-2V4q0-2 2-2M14 2v6h5M8 12h7m-7 4h5',
nodes:'M6 3h5v5H6zM15 15h6v6h-6zM3 15h6v6H3zM8.5 8v4M6 15v-3h12v3',
edge:'M7 5a2.5 2.5 0 1 0-5 0 2.5 2.5 0 0 0 5 0M22 19a2.5 2.5 0 1 0-5 0 2.5 2.5 0 1 0 5 0M7 5h2a3 3 0 0 1 3 3v8a3 3 0 0 0 3 3h2',
code:'m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16',
spark:'M10 3q1 8 8 9-7 1-8 9-1-8-8-9 7-1 8-9ZM19 2v6m-3-3h6m-2 12v4m-2-2h4',
target:'M12 4a8 8 0 1 0 0 16 8 8 0 1 0 0-16M12 2v4M12 18v4M2 12h4m12 0h4M12 10a2 2 0 1 0 0 4 2 2 0 1 0 0-4',
send:'m21 3-7 18-4-8-8-4zM10 13 21 3',
chat:'M5 4h14q2 0 2 2v10q0 2-2 2H9l-6 4V6q0-2 2-2M8 9h8m-8 4h5',
bolt:'M14 2 4 14h7l-1 8 10-12h-7z',check:'m4 12 5 5L20 6',
search:'M10.5 3a7.5 7.5 0 1 0 0 15 7.5 7.5 0 0 0 0-15M16 16l5 5',
box:'m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5',
reload:'M20 10a8 8 0 0 0-14-4L3 9m0-5v5h5m-4 5a8 8 0 0 0 14 4l3-3m0 5v-5h-5',
book:'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
info:'M12 22a10 10 0 1 0 0-20 10 10 0 1 0 0 20M12 11v5m0-9v.2',
git:'M9 22v-3.6c-3.7 1.2-3.7-2-5.2-2.5M15 22v-4a3.5 3.5 0 0 0-1-2.5c3.3-.4 6.5-1.6 6.5-7a5.4 5.4 0 0 0-1.6-3.8A5 5 0 0 0 18.7 1s-1.3-.4-4.1 1.4a14 14 0 0 0-5.2 0C6.6.6 5.3 1 5.3 1a5 5 0 0 0-.2 3.7A5.4 5.4 0 0 0 3.5 8.5c0 5.4 3.2 6.6 6.5 7A3.5 3.5 0 0 0 9 18v4'
};

export type IconName = keyof typeof paths

export function Icon({name}: {name: IconName}) {
  return <svg className="ic" aria-hidden="true" viewBox="0 0 24 24"><path d={paths[name]} /></svg>
}

export function Logo() {
  return <svg className="logo" viewBox="0 0 38 40" fill="none" aria-hidden="true"><path d="M19 1 36 10.5 19 20 2 10.5Z" fill="#91beff"/><path d="M2 10.5 19 20v18L2 28.5Z" fill="#4265fa"/><path d="M36 10.5 19 20v18L36 28.5Z" fill="#668bff"/><path d="m13 15-6 4 6 4M25 15l6 4-6 4m-4-10-4 13" fill="none" stroke="white" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"/></svg>
}

export function ProjectTile({name}: {name: string}) {
  const index = [...name].reduce((value, char) => value + char.charCodeAt(0), 0) % 4
  const icons = ['code', 'bolt', 'layers', 'box'] as const
  return <span className={'tile t' + index}><Icon name={icons[index]} /></span>
}

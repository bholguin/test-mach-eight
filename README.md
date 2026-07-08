# test-mach-eight

## Script: organización heurística de SVG

Se agregó `svg_heuristic_organizer.py`, un script en Python para reorganizar
elementos SVG con heurísticas conservadoras:

- Reordena bloques contiguos de elementos dibujables (`path`, `line`, `polyline`,
  `polygon`, `rect`, `circle`, `ellipse`) que sean *stroke-only* (`fill="none"`),
  usando:
  - vecino más cercano (nearest-neighbor)
  - mejora local 2-opt
- Redondea valores numéricos para reducir ruido/tamaño.
- Elimina grupos vacíos (`<g>`) opcionalmente.
- Escribe salida con indentación legible.

### Uso

```bash
python3 svg_heuristic_organizer.py input.svg output.svg
```

Opciones:

- `--round N`: redondea a `N` decimales (`-1` desactiva el redondeo).
- `--keep-empty-groups`: conserva grupos vacíos.
- `--no-pretty`: no reindenta el XML.

### Ejemplo

```bash
python3 svg_heuristic_organizer.py dibujo.svg dibujo.organizado.svg --round 2
```

> Nota: la reordenación está pensada para SVG tipo plotter (trazos sin relleno).
> En artes con superposición compleja, puede alterar el orden visual.

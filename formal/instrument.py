"""Copy verbatim RTL into the isolated job, inserting only in-module observers."""
from pathlib import Path

HERE = Path(__file__).resolve().parent


def instrument():
    parts = []
    for name in ('core', 'fifo', 'host_spi', 'dmem_cap'):
        rtl = (HERE.parent / 'src' / f'wf_{name}.v').read_text()
        monitor = {'host_spi': 'host', 'dmem_cap': 'capture'}.get(name, name)
        snippet = (HERE / f'{monitor}.vh').read_text()
        if rtl.count('endmodule') != 1 or not rtl.rstrip().endswith('endmodule'):
            raise ValueError(name)
        parts.append(rtl.replace('endmodule', snippet + 'endmodule'))
    return '\n'.join(parts)


if __name__ == '__main__':
    with Path('checked.v').open('x') as out:
        out.write(instrument())

import hashlib
from pathlib import Path
import shutil
import tarfile
import tempfile


def properties(spec):
    name = spec['workload']
    if name == 'mixgraph':
        distribution = 'mixgraph'
        ratios = ('0.83', '0.14', '0.03', '0')
    else:
        letter, distribution = name.split('-')
        distribution = {'zipf': 'zipfian', 'unif': 'uniform'}[distribution]
        ratios = {'A': ('0.5', '0.5', '0', '0'), 'B': ('0.95', '0.05', '0', '0'),
                  'C': ('1', '0', '0', '0'), 'E': ('0', '0', '0.95', '0.05')}[letter]
    values = dict(recordcount=spec['items'], operationcount=spec['requests'],
                  workload='site.ycsb.workloads.CoreWorkload', readallfields='true',
                  **dict(zip(('readproportion', 'updateproportion', 'scanproportion', 'insertproportion'), ratios)),
                  requestdistribution=distribution)
    if name.startswith('E-'):
        values.update(maxscanlength=100, scanlengthdistribution='uniform')
    return ''.join(f'{key}={value}\n' for key, value in values.items())


def archive_jars(archive):
    with tarfile.open(archive) as tar:
        members = [m for m in tar.getmembers() if m.isfile() and m.name.endswith(".jar")]
    names = [Path(m.name).name for m in members]
    if len(names) != len(set(names)):
        raise ValueError("Duplicate JAR basenames in RocksDB archive")
    for prefix in ("core-", "rocksdb-binding-", "rocksdbjni-", "HdrHistogram-",
                   "htrace-core4-", "jackson-core-asl-", "jackson-mapper-asl-",
                   "jcip-annotations-", "slf4j-api-"):
        if not any(n.startswith(prefix) for n in names):
            raise ValueError("RocksDB archive is missing dependency " + prefix)
    return members


def jar_directory(archive):
    key = hashlib.sha256(archive.read_bytes()).hexdigest() if archive.is_file() else '<archive-sha256>'
    return archive.parent / '.cache' / key


def prepare_jars(archive, destination):
    if destination.is_dir():
        return
    members = archive_jars(archive)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.extract-', dir=destination.parent) as temp:
        staging = Path(temp)
        with tarfile.open(archive) as bundle:
            for member in members:
                with bundle.extractfile(member) as source, (staging / Path(member.name).name).open('wb') as output:
                    shutil.copyfileobj(source, output)
        staging.chmod(0o755)
        staging.rename(destination)

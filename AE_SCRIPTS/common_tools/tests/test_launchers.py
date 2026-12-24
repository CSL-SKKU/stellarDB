"""Command contracts and simulated campaigns. Never run a DB or reset a disk."""
import contextlib
import csv
import importlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

AE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(AE))
from common_tools import runner, storage
from common_tools.backends import get_backend
from kvell import adapter as kvell
from rocksdb import adapter as rocksdb
from splinterdb import adapter as splinterdb
from stellardb import adapter as stellardb
import fig5_7_8


class Commands(unittest.TestCase):
    def plan(self, db, name='fig5_7_8', options=()):
        figure = importlib.import_module(name)
        args = figure.build_parser().parse_args(['--db', db, '--dry-run', *options])
        backend = get_backend(args)
        backend.check_figure(name)
        return args, backend, [backend.compile_point(p) for p in figure.plan(args)]

    def test_stellar_all_figures_keep_command_options(self):
        counts = {'fig5_7_8':54, 'fig9_10':5, 'fig11':10, 'fig12':42,
                  'fig13':13, 'fig14':32, 'fig15':2, 'fig16':2}
        for name, count in counts.items():
            with self.subTest(figure=name):
                args, backend, points = self.plan('stellardb', name)
                self.assertEqual(len(points), count)
                for point in points:
                    self.assertEqual('--splitmix64' in point['options'], name == 'fig16')
                argv = backend.steps(points[0], Path('/tmp/run'), Path('/tmp/session'))[0]['argv']
                if name == 'fig14':
                    self.assertEqual(argv[5:], [str(args.repo/'test/test_main'), '100000000', '1', 'A', '1', 'zipf'])
                else:
                    self.assertEqual(argv[5:12], [str(args.repo/'main'), '-D', str(storage.STELLARDB), '-k', '1024', '-m', '67108864'])
                    self.assertIn('--report-out', argv)
                    self.assertEqual(argv[-3:], ['1', '6', '54'] if name == 'fig13' else ['1','48','12'])
                    if name != 'fig15':
                        start = argv.index('-R5')
                        self.assertEqual(argv[start:start+len(stellardb.MAINTENANCE)], stellardb.MAINTENANCE)
        _, backend, points = self.plan('stellardb', 'fig15')
        off = backend.steps(points[1], Path('/tmp/run'), Path('/tmp'))[0]['argv']
        self.assertNotIn('-R5', off)
        self.assertIn('ycsb_d_latest', off)

    def test_database_paths(self):
        custom = str(storage.MOUNT / 'test-db')
        for db in ('stellardb', 'rocksdb', 'splinterdb'):
            with self.subTest(db=db):
                _, backend, points = self.plan(db, options=['--db-root', custom])
                out = Path('/tmp/point')
                for step in backend.steps(points[0], out, out.parent):
                    self.assertIn('rocksdb.dir=' + custom if db == 'rocksdb' else custom, step['argv'])
        for db, figure, path in [('kvell', 'fig11', custom), ('stellardb', 'fig14', custom),
                                 ('rocksdb', 'fig11', '/tmp/test-db'),
                                 ('splinterdb', 'fig5_7_8', str(storage.MOUNT / 'swap.img'))]:
            with self.subTest(db=db, path=path), self.assertRaises(ValueError):
                self.plan(db, figure, ['--db-root', path])
        with self.assertRaises(ValueError):
            storage.check_inputs([storage.MOUNT / 'results'])

    def test_selectors_preserve_order_and_repetitions(self):
        _, _, points = self.plan('stellardb', options=['--workloads','C-unif','A-zipf','--cache-gib','32','8'])
        names, plan = runner.prepare_plan(points, 2)
        self.assertEqual(names, ['C-unif_cache-32GiB','C-unif_cache-8GiB','A-zipf_cache-32GiB','A-zipf_cache-8GiB'])
        self.assertEqual([p['repeat'] for p in plan], [1,2]*4)
        self.assertEqual(plan[1]['run_directory'], 'C-unif_cache-32GiB/repeat_2')

    def test_splinter_preserves_both_original_commands(self):
        args, backend, points = self.plan('splinterdb', options=['--workloads','mixgraph','E-unif','--cache-gib','8'])
        out = Path('/tmp/point')
        for p in points:
            for step in backend.steps(p, out, out.parent):
                load = step['phase']=='load'
                trace = 'my_ycsb_load' if load else ('my_mixgraph_small' if p['settings']['workload']=='mixgraph' else 'my_ycsb_unif_e')
                count = 100000000 if load else p['benchmark']['requests']
                self.assertEqual(step['argv'],
                    ['numactl','-N','0','-m','0',str(args.binary),'ycsb_test',
                     str(out/step['phase']),str(args.traces/trace),'60',str(count),'8192']+
                    ([] if load else ['-e'])+
                    ['--db-location',str(storage.SPLINTERDB),'--stats','--set-O_DIRECT',
                     '--db-capacity-gib','200','--filter-remainder-size','4','--key-size','8','--data-size','1016'])
        self.assertEqual([p['benchmark']['requests'] for p in points], [5000000,2000000])

    def test_splinter_local_dependencies(self):
        args, backend, points = self.plan('splinterdb', options=['--workloads','C-zipf','--cache-gib','8'])
        deps=AE/'splinterdb/deps'
        self.assertEqual(args.repo,deps)
        self.assertEqual(args.binary,deps/'driver_test')
        self.assertEqual(args.traces,(deps/'traces').resolve())
        self.assertEqual(backend.library,deps/'build/release/lib/libsplinterdb.so')
        self.assertEqual(backend.input_paths(points),[args.binary,backend.library])
        self.assertEqual(backend.source_paths(),[AE/'splinterdb/adapter.py'])

    def test_kvell_preserves_binaries_and_worker_counts(self):
        args, backend, points = self.plan('kvell', options=['--workloads','A-zipf','E-unif','mixgraph','--cache-gib','8'])
        tails = [backend.steps(p,Path('/tmp/run'),Path('/tmp'))[0]['argv'][-3:] for p in points]
        self.assertEqual([t[1:] for t in tails], [['1','60'],['1','48'],['1','48']])
        self.assertEqual([Path(t[0]).name for t in tails], ['8G_100M_A_Zipf','8G_100M_E_Unif_12L','8G_100M_DBBENCH_12L'])

    def test_kvell_uses_separate_dataset_binaries_even_at_100m(self):
        deps = AE / 'kvell/deps'
        _, backend, points = self.plan('kvell', options=['--workloads','A-zipf','--cache-gib','8'])
        self.assertEqual(backend.binary(points[0]), deps / 'fig5_10/8G_100M_A_Zipf')
        _, backend, points = self.plan('kvell','fig11', ['--workloads','A-zipf','--keys-millions','20','100'])
        self.assertEqual(backend.input_paths(points), [deps / 'fig11/8G_20M_A_Zipf', deps / 'fig11/8G_100M_A_Zipf'])
        for figure in ('fig5_7_8', 'fig9_10', 'fig11'):
            with self.subTest(figure=figure):
                _, backend, points = self.plan('kvell', figure)
                backend.validate(points)

    def test_rocksdb_legacy_environment_and_dataset_size(self):
        _, backend, points = self.plan('rocksdb','fig11', ['--legacy','--workloads','A-zipf','--keys-millions','20'])
        _, points = backend.prepare_plan('fig11', points, 1)
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            backend.prepare_run(points[0],out,out)
            self.assertIn('recordcount=20000000\n',(out/'run.properties').read_text())
            steps=backend.steps(points[0],out,out)
            self.assertEqual([s['argv'][-1] for s in steps],['-load','-t'])
            self.assertEqual([int(s['env']['CAPACITY']) for s in steps],[8*2**30]*2)
            self.assertTrue(all(s['argv'][:5] == ['numactl', '-N', '0', '-m', '0'] for s in steps))
            self.assertEqual([s['pause_seconds'] for s in steps],[5,0])
            self.assertEqual([s['collect_swap'] for s in steps],[False,True])
            for step in steps:
                self.assertIn('threadcount=60', step['argv'])
                self.assertNotIn('measurement.histogram.verbose=true', step['argv'])
                self.assertEqual(step['unset_env'],['ROCKSDB_DIRECT'])
                self.assertIn('recordcount=20000000\n',(out/(step['phase']+'.properties')).read_text())
            self.assertEqual(backend.reset_command(points[0])[-1], '--nodiscard')

    def test_mixgraph_request_counts(self):
        for db in ('stellardb', 'kvell', 'splinterdb', 'rocksdb'):
            group = 'MixGraph' if db == 'rocksdb' else 'mixgraph'
            _, backend, points = self.plan(db, options=['--workloads', group, '--cache-gib', '64'])
            expected = 5_000_000 if db in ('rocksdb', 'splinterdb') else 100_000_000
            self.assertEqual(points[0]['benchmark']['requests'], expected)
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            _, backend, points = self.plan('rocksdb', 'fig9_10', ['--legacy', '--workloads', 'MixGraph'])
            _, plan = backend.prepare_plan('fig9_10', points, 1)
            backend.prepare_run(plan[0], out, out)
            for step in backend.steps(plan[0], out, out):
                self.assertEqual(step['argv'][:5], ['numactl', '-N', '0', '-m', '0'])
                count = {'E-zipf': 2_000_000, 'mixgraph': 5_000_000}.get(step['workload'], 100_000_000)
                props = (out / (step['phase'] + '.properties')).read_text().splitlines()
                self.assertIn(f'operationcount={count}', props)

    def test_rocksdb_uses_local_dependencies(self):
        args, backend, points = self.plan('rocksdb', options=['--workloads','MixGraph','--cache-gib','8'])
        deps=AE/'rocksdb/deps'
        self.assertEqual(args.repo,AE/'rocksdb')
        self.assertEqual(args.rocksdb_archive.parent,deps)
        self.assertEqual(backend.mixgraph_library,deps/'libMixGraph.so')
        steps=backend.steps(points[0],Path('/tmp/run'),Path('/tmp/session'))
        for step in steps:
            self.assertIn('-Djava.library.path='+str(deps),step['argv'])
            self.assertEqual(step['argv'][step['argv'].index('-cp')+1],str(backend.jars/'*'))
            self.assertNotIn('/usr/lib/libMixGraph.so', ' '.join(step['argv']))

    def test_unsupported_combinations_fail_before_side_effects(self):
        for figure in ('fig12', 'fig13', 'fig14', 'fig15', 'fig16'):
            for db in ('kvell', 'rocksdb', 'splinterdb'):
                with self.subTest(db=db, figure=figure), contextlib.redirect_stderr(io.StringIO()), \
                        self.assertRaises(SystemExit):
                    self.plan(db, figure)

    def test_memory_limited_figures_exclude_splinterdb(self):
        for name in ('fig9_10', 'fig11'):
            figure = importlib.import_module(name)
            with self.subTest(figure=name), contextlib.redirect_stdout(io.StringIO()) as preview:
                figure.main(['--db', 'all', '--dry-run'])
                engines = [line for line in preview.getvalue().splitlines() if line.startswith('[')]
                self.assertEqual(engines, ['[stellardb]', '[kvell]', '[rocksdb]'])
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    figure.main(['--db', 'splinterdb', '--dry-run'])
                with tempfile.TemporaryDirectory() as tmp:
                    manifest = dict(figure=name, db='all', databases=['stellardb', 'splinterdb'])
                    (Path(tmp) / 'config.json').write_text(json.dumps(manifest))
                    with self.assertRaisesRegex(ValueError, 'splinterdb'):
                        figure.main(['--resume', tmp, '--dry-run'])

    def test_rocksdb_workload_settings(self):
        threads = {'C-zipf': 240, 'A-zipf': 240, 'B-zipf': 240, 'E-zipf': 60,
                   'C-unif': 480, 'A-unif': 480, 'B-unif': 120, 'E-unif': 60, 'mixgraph': 120}
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            for figure, total, resets in [('fig5_7_8', 54, 12), ('fig9_10', 5, 1)]:
                for legacy in (False, True):
                    _, backend, points = self.plan('rocksdb', figure, options=['--legacy'] if legacy else [])
                    _, plan = backend.prepare_plan(figure, points, 1)
                    self.assertEqual(len(plan), total)
                    self.assertEqual(sum(p['paper_new_database'] for p in plan), resets if legacy else total)
                    for point in plan:
                        name = point['benchmark']['workload']
                        count = 2_000_000 if name.startswith('E-') else 100_000_000
                        if name == 'mixgraph':
                            count = 5_000_000
                        self.assertEqual(point['benchmark']['requests'], count)
                        backend.prepare_run(point, out, out)
                        self.assertIn(f'operationcount={count}', (out/'run.properties').read_text().splitlines())
                        steps = backend.steps(point, out, out)
                        if not legacy:
                            self.assertEqual([s['phase'] for s in steps], ['load', 'run'])
                            self.assertIn('threadcount=60', steps[0]['argv'])
                        self.assertIn(f'threadcount={60 if legacy else threads[name]}', steps[-1]['argv'])

    def test_paper_rocksdb_sequences_cache_labels_and_resume(self):
        _, backend, points = self.plan('rocksdb', options=['--legacy','--workloads','YCSB',
                                                          '--cache-gib','32','64'])
        names, plan = backend.prepare_plan('fig5_7_8', points, None)
        self.assertEqual(len(plan), 16)
        sequence = ['C-zipf','A-zipf','B-zipf','E-zipf','C-unif','A-unif','B-unif','E-unif']
        for start in range(0, len(plan), 8):
            batch = plan[start:start+8]
            self.assertEqual([p['benchmark']['workload'] for p in batch], sequence)
            self.assertEqual([p['paper_new_database'] for p in batch], [True]+[False]*7)
            self.assertEqual(len({p['benchmark']['cache_gib'] for p in batch}), 1)
            capacity = str(backend.cache_bytes(batch[0]))
            for p in batch:
                for step in backend.steps(p,Path('/tmp/out'),Path('/tmp/session')):
                    self.assertEqual(step['env']['CAPACITY'], capacity)
        self.assertEqual(backend.cache_bytes(plan[0]),32*2**30)
        self.assertEqual(backend.cache_bytes(plan[8]),64*2**30)
        tail=backend.steps(plan[1],Path('/tmp/out'),Path('/tmp/session'))
        self.assertEqual([s['phase'] for s in tail],['run'])
        restarted=backend.execution_point(plan[2],restarting=True)
        self.assertTrue(restarted['paper_new_database'])
        self.assertEqual(restarted['paper_predecessors'],['C-zipf','A-zipf'])
        steps=backend.steps(restarted,Path('/tmp/out'),Path('/tmp/session'))
        self.assertEqual([s['workload'] for s in steps],['mixgraph','C-zipf','A-zipf','B-zipf'])
        for step in steps:
            self.assertIn('threadcount=60',step['argv'])
            self.assertIn('measurement.histogram.verbose=true',step['argv'])
        at64=backend.steps(plan[8],Path('/tmp/out'),Path('/tmp/session'))[0]['argv']
        self.assertEqual(at64[:5], ['numactl', '-N', '0', '-m', '0'])
        _, backend, points = self.plan('rocksdb','fig9_10',['--legacy','--workloads','MixGraph'])
        _, plan = backend.prepare_plan('fig9_10',points,None)
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]['paper_predecessors'],['C-zipf','A-zipf','B-zipf','E-zipf'])
        with self.assertRaisesRegex(ValueError,'A-zipf and C-zipf'):
            backend.prepare_plan('fig11',points,1)

    def test_short_comparison_and_explicit_overrides(self):
        with patch.multiple(fig5_7_8, WORKLOADS=['C-zipf'], CACHE_GIB=[8]):
            with contextlib.redirect_stdout(io.StringIO()) as preview:
                fig5_7_8.main(['--db', 'all', '--dry-run'])
            self.assertEqual(preview.getvalue().count('1 measurements remaining'), 4)
            self.assertEqual(preview.getvalue().count("'workload': 'C-zipf', 'cache_gib': 8"), 4)
            with contextlib.redirect_stdout(io.StringIO()) as preview:
                fig5_7_8.main(['--db', 'rocksdb', '--dry-run', '--workloads', 'YCSB',
                               '--cache-gib', '2', '--repeat', '2'])
            self.assertIn('16 measurements remaining', preview.getvalue())
            self.assertEqual(preview.getvalue().count("'cache_gib': 2,"), 16)

    def test_rocksdb_workload_groups_and_database_specific_choices(self):
        for name, ycsb_count in [('fig5_7_8',8), ('fig9_10',4)]:
            figure = importlib.import_module(name)
            cache = ['--cache-gib','8'] if name == 'fig5_7_8' else []
            for group, count in [('YCSB',ycsb_count), ('MixGraph',1)]:
                with self.subTest(figure=name,group=group):
                    args = figure.build_parser().parse_args(['--workloads',group,'--db=rocksdb',*cache])
                    self.assertEqual(len(figure.plan(args)),count)
            _, backend, points = self.plan('rocksdb',name,cache)
            self.assertEqual(len(points),ycsb_count+1)
            _, backend, points = self.plan('rocksdb',name,['--workloads','YCSB',*cache])
            _, plan = backend.prepare_plan(name,points,1)
            self.assertEqual([p['benchmark']['workload'] for p in plan[:4]],
                             ['C-zipf','A-zipf','B-zipf','E-zipf'])
            if name == 'fig9_10':
                self.assertTrue(all(p['benchmark']['cache_gib']==4 and p['memory_gib']==8 for p in plan))
            for value in ('A-zipf','C-zipf','mixgraph','YCSB MixGraph'):
                with self.subTest(figure=name,invalid=value), contextlib.redirect_stderr(io.StringIO()), \
                        self.assertRaises(SystemExit) as error:
                    figure.main(['--db','rocksdb','--workloads',value,'--dry-run'])
                self.assertEqual(error.exception.code,2)
            for db in (['stellardb', 'kvell', 'splinterdb'] if name == 'fig5_7_8' else ['stellardb', 'kvell']):
                args = figure.build_parser().parse_args(['--db',db,'--workloads','C-zipf'])
                self.assertEqual({p['benchmark']['workload'] for p in figure.plan(args)},{'C-zipf'})
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    figure.build_parser().parse_args(['--db',db,'--workloads','YCSB'])
            with contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit):
                figure.main(['--db','rocksdb','--help'])
            self.assertIn('--workloads {YCSB,MixGraph}',output.getvalue())

    def test_fig11_order_and_fresh_database(self):
        _, backend, points = self.plan('rocksdb','fig11', ['--keys-millions','40','20'])
        _, plan = backend.prepare_plan('fig11', points, None)
        self.assertEqual(len(plan),4)
        self.assertEqual([(p['repeat'], p['benchmark']['keys'], p['benchmark']['workload']) for p in plan[:4]],
                         [(1,40000000,'C-zipf'), (1,40000000,'A-zipf'),
                          (1,20000000,'C-zipf'), (1,20000000,'A-zipf')])
        self.assertTrue(all(p['paper_new_database'] for p in plan))

    def test_paper_latency_aggregation_is_median(self):
        _, backend, _ = self.plan('rocksdb')
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'avg.csv'
            rows=[dict(repeat=i+1,throughput_rps=rate,latency_avg_ms=latency,latency_p99_ms=latency*2)
                  for i,(rate,latency) in enumerate([(10,1),(20,2),(60,30)])]
            backend.write_averages(path,dict(workload='A-zipf'),rows,3)
            with path.open() as stream: paper=next(csv.DictReader(stream))
            self.assertEqual(float(paper['throughput_rps']),30)
            self.assertEqual(float(paper['latency_avg_ms']),2)
            self.assertEqual(float(paper['latency_p99_ms']),4)
            self.assertEqual(list(Path(temp).iterdir()),[path])

    def test_paper_memory_charges_and_cache_policy(self):
        _, backend, points = self.plan('rocksdb','fig9_10',['--workloads','YCSB'])
        from unittest.mock import Mock
        group=Mock()
        with patch('common_tools.runner.memory_group',return_value=group) as create:
            self.assertIs(backend.memory_group(Path('/tmp/one'),points[0]),group)
            backend.release_memory_group(group)
            self.assertIs(backend.memory_group(Path('/tmp/two'),points[1]),group)
            create.assert_called_once()
            group.rmdir.assert_not_called()
            backend.finish_session()
            group.rmdir.assert_called_once()
        with patch.object(Path,'write_text') as write, patch('rocksdb.adapter.time.sleep') as sleep, patch('os.sync') as sync:
            backend.before_step(points[0], {'phase': 'hold_open'})
            write.assert_not_called()
            sleep.assert_not_called()
            backend.before_step(points[0],{})
            write.assert_called_once_with('3\n')
            sleep.assert_called_once_with(5)
            sync.assert_not_called()
            sleep.reset_mock()
            backend.before_step(points[0],{'pause_seconds':0})
            sleep.assert_not_called()

    def test_top_level_drivers_default_to_stellardb(self):
        for name in ('fig5_7_8','fig9_10','fig11','fig12','fig13','fig14','fig15','fig16','recovery_performance','recovery_correctness'):
            with self.subTest(name=name):
                cmd = [sys.executable, '-B', str(AE / (name + '.py'))]
                preview = subprocess.check_output([*cmd, '--dry-run'], text=True)
                explicit = subprocess.check_output([*cmd, '--db', 'stellardb', '--dry-run'], text=True)
                self.assertEqual(preview, explicit)
                self.assertIn('stellardb/results/', preview)
                self.assertIn('--db', subprocess.check_output([*cmd, '--help'], text=True))


class RocksDBDependencies(unittest.TestCase):
    def archive(self, root, content, extra=False):
        archive=root/'binding.tar.gz'
        names=[prefix+'test.jar' for prefix in (
            'core-','rocksdb-binding-','rocksdbjni-','HdrHistogram-','htrace-core4-',
            'jackson-core-asl-','jackson-mapper-asl-','jcip-annotations-','slf4j-api-')]
        if extra:
            names.append('old-extra.jar')
        with tarfile.open(archive,'w:gz') as tar:
            for name in names:
                item=tarfile.TarInfo('lib/'+name)
                item.size=len(content)
                tar.addfile(item,io.BytesIO(content))
        return archive

    def backend(self, archive):
        args=fig5_7_8.build_parser().parse_args(['--db','rocksdb','--rocksdb-archive',str(archive)])
        return get_backend(args)

    def test_new_sessions_and_resume_reuse_extracted_jars(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            archive=self.archive(root,b'original')
            first=self.backend(archive)
            first.prepare_session(root/'session1')
            jar=first.jars/'core-test.jar'
            timestamp=jar.stat().st_mtime_ns
            with patch('rocksdb.ycsb.tarfile.open',side_effect=AssertionError('archive reopened')):
                first.prepare_session(root/'session1')
                second=self.backend(archive)
                second.prepare_session(root/'session2')
            self.assertEqual(first.jars,second.jars)
            self.assertEqual(jar.stat().st_mtime_ns,timestamp)
            self.assertEqual(jar.read_bytes(),b'original')
            self.assertFalse((root/'session1/runtime/jars').exists())
            self.assertFalse((root/'session2/runtime/jars').exists())

    def test_changed_archive_uses_new_cache_without_old_jars(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            first=self.backend(self.archive(root,b'original',extra=True))
            first.prepare_session(root/'session1')
            second=self.backend(self.archive(root,b'changed'))
            second.prepare_session(root/'session2')
            self.assertNotEqual(first.jars,second.jars)
            self.assertEqual((first.jars/'core-test.jar').read_bytes(),b'original')
            self.assertEqual((second.jars/'core-test.jar').read_bytes(),b'changed')
            self.assertFalse((second.jars/'old-extra.jar').exists())

    def test_interrupted_extraction_is_not_reused(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            backend=self.backend(self.archive(root,b'original'))
            with patch('rocksdb.ycsb.shutil.copyfileobj',side_effect=OSError('interrupted')):
                with self.assertRaisesRegex(OSError,'interrupted'):
                    backend.prepare_session(root/'session1')
            self.assertFalse(backend.jars.exists())
            backend.prepare_session(root/'session2')
            self.assertEqual((backend.jars/'core-test.jar').read_bytes(),b'original')
            self.assertEqual(list(backend.jars.parent.iterdir()),[backend.jars])


class Metrics(unittest.TestCase):
    def test_kvell_latency_units_and_request_count(self):
        text = '(run_workload,12) [1000ms] YCSB E - Unif - 2000000 requests (2000000 req/s)\n# AVG - 123 us\n# 99p - 900 us\n'
        self.assertEqual(kvell.parse_metrics(text,'E-unif',2000000),
                         dict(throughput_rps=2000000, time_s=1, latency_avg_ms=.123, latency_p99_ms=.9))
        with self.assertRaises(ValueError):
            kvell.parse_metrics(text.replace('2000000 requests','1 requests'),'E-unif',2000000)

    def test_rocksdb_weighted_latency_and_failed_operations(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'run.log'
            path.write_text('[OVERALL], Throughput(ops/sec), 100\n[OVERALL], RunTime(ms), 1000\n'
                            '[READ], Operations, 75\n[READ], AverageLatency(us), 100\n[READ], 99thPercentileLatency(us), 500\n'
                            '[UPDATE], Operations, 25\n[UPDATE], AverageLatency(us), 300\n[UPDATE], 99thPercentileLatency(us), 900\n'
                            '[READ], 100, 75\n[UPDATE], 300, 24\n[UPDATE], 900, 1\n')
            result=rocksdb.parse_metrics(path,100)
            self.assertEqual(result['latency_avg_ms'],.15)
            self.assertEqual(result['latency_p99_ms'],.3)
            with path.open('a') as stream: stream.write('[READ], Return=ERROR, 1\n')
            with self.assertRaisesRegex(ValueError,'failed operations'):
                rocksdb.parse_metrics(path,100)

    def test_missing_histogram_is_not_an_operation_p99_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'run.log'
            path.write_text('[OVERALL], Throughput(ops/sec), 1\n[OVERALL], RunTime(ms), 1000\n'
                            '[READ], Operations, 1\n[READ], AverageLatency(us), 100\n'
                            '[READ], 99thPercentileLatency(us), 100\n')
            with self.assertRaisesRegex(ValueError,'histogram'):
                rocksdb.parse_metrics(path,1)
            self.assertEqual(rocksdb.parse_metrics(path,1,require_histogram=False)['latency_p99_ms'],'')


class Campaigns(unittest.TestCase):
    @contextlib.contextmanager
    def isolated(self, process):
        """Only temporary result files may be written; all host operations are intercepted."""
        real_write=Path.write_text
        def write(path,*args,**kwargs):
            if path == Path('/proc/sys/vm/drop_caches'):
                return 2
            return real_write(path,*args,**kwargs)
        with contextlib.ExitStack() as stack:
            for target, replacement in [
                ('common_tools.runner.run_logged',process),
                ('common_tools.runner.experiment_lock',contextlib.nullcontext),
                ('common_tools.runner.result_permissions',lambda p:None),
                ('common_tools.runner.os.geteuid',lambda:0),
                ('common_tools.runner.os.sync',lambda:None),
                ('common_tools.runner.os.umask',lambda m:None),
                ('common_tools.runner.resource.setrlimit',lambda *a:None),
                ('common_tools.runner.shutil.which',lambda n:n),
                ('common_tools.runner.subprocess.run',lambda *a,**kw:None),
                ('kvell.adapter.Adapter.prepare_run',lambda *a:None),
                ('rocksdb.adapter.time.sleep',lambda *a:None),
            ]:
                stack.enter_context(patch(target,replacement))
            stack.enter_context(patch.object(Path,'write_text',write))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            yield

    def inputs(self, root, db):
        binary=root/'main'
        binary.write_text('test fixture, never executed\n');binary.chmod(0o755)
        extra=[]
        if db=='kvell':
            directory=root/'bin';directory.mkdir()
            (directory/'8G_100M_C_Zipf').write_bytes(binary.read_bytes())
            (directory/'8G_100M_C_Zipf').chmod(0o755)
            extra=['--binaries',str(directory)]
        if db=='splinterdb':
            library=root/'build/release/lib/libsplinterdb.so'
            library.parent.mkdir(parents=True)
            library.write_text('test fixture, never loaded\n')
            traces=root/'traces';traces.mkdir()
            for name in ('my_ycsb_load','my_ycsb_zipf_c'):
                (traces/name).write_text('test fixture\n')
                (traces/(name+'.lc')).write_text('100000000\n')
            extra=['--binary',str(binary),'--traces',str(traces)]
        if db=='rocksdb':
            archive=root/'binding.tar'
            with tarfile.open(archive,'w') as tar:
                for prefix in ('core-','rocksdb-binding-','rocksdbjni-','HdrHistogram-','htrace-core4-',
                               'jackson-core-asl-','jackson-mapper-asl-','jcip-annotations-','slf4j-api-'):
                    item=tarfile.TarInfo('lib/'+prefix+'test.jar');item.size=1
                    tar.addfile(item,io.BytesIO(b'x'))
            extra=['--rocksdb-archive',str(archive)]
        return extra

    def test_rocksdb_resume_rebuilds_a_partly_modified_shared_database(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            extra=self.inputs(root,'rocksdb')
            output=root/'session'
            phases=[]
            fail=True
            def process(argv,log,cwd,group=None,env=None):
                nonlocal fail
                phases.append(log.name)
                if log.name=='reset.log':
                    log.write_text('simulated format\n');return
                if log.parent.parent.name.startswith('A-zipf') and log.name=='run.log' and fail:
                    fail=False
                    raise RuntimeError('partial A write')
                properties = dict(line.split('=',1) for line in log.with_suffix('.properties').read_text().splitlines())
                requests = int(properties['operationcount'])
                log.write_text('[OVERALL], Throughput(ops/sec), 1000000\n[OVERALL], RunTime(ms), 100000\n'
                               f'[READ], Operations, {requests}\n[READ], AverageLatency(us), 100\n'
                               f'[READ], 99thPercentileLatency(us), 100\n[READ], 100, {requests}\n')
            argv=['--db','rocksdb','--legacy','--repo',str(root),'--workloads','YCSB',
                  '--cache-gib','8','--repeat','1','--output-dir',str(output),*extra]
            with self.isolated(process):
                with self.assertRaisesRegex(RuntimeError,'partial A write'):
                    fig5_7_8.main(argv)
                self.assertEqual(phases,['reset.log','load.log','run.log','run.log'])
                fig5_7_8.main(['--resume',str(output)])
                self.assertEqual(phases[4:],['reset.log','load.log','prepare_0_C-zipf.log']+['run.log']*7)
                with (output/'summary.csv').open() as stream: rows=list(csv.DictReader(stream))
                self.assertEqual([r['workload'] for r in rows],
                                 ['C-zipf','A-zipf','B-zipf','E-zipf','C-unif','A-unif','B-unif','E-unif'])
                execution=json.loads((output/rows[1]['run_directory']/'execution-point.json').read_text())
                self.assertTrue(execution['paper_resume_replay'])
                self.assertTrue((output/'A-zipf_cache-8GiB/avg.csv').is_file())

    def test_fig11_reloads_each_dataset_workload_and_repetition(self):
        import fig11
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            extra=self.inputs(root,'rocksdb')
            output=root/'session'
            phases=[]
            records=[]
            group=Mock()
            def process(argv,log,cwd,group=None,env=None):
                phases.append(log.name)
                if log.name=='reset.log':
                    self.assertEqual(argv[-1],'--nodiscard')
                    log.write_text('simulated reset\n');return
                if log.name == 'hold_open.log':
                    self.assertEqual(argv[-5:], ['HoldOpen', '/scratch0/rocksdb', '5', '30', '1800'])
                    return
                self.assertIn('threadcount=60' if log.name == 'load.log' else 'threadcount=240', argv)
                properties=dict(line.split('=',1) for line in log.with_suffix('.properties').read_text().splitlines())
                records.append(int(properties['recordcount']))
                self.assertEqual(properties['operationcount'],'100000000')
                self.assertEqual(env['CAPACITY'],str(8*2**30))
                log.write_text('[OVERALL], Throughput(ops/sec), 1000000\n[OVERALL], RunTime(ms), 100000\n'
                               '[READ], Operations, 100000000\n[READ], AverageLatency(us), 100\n')
            argv=['--db','rocksdb','--repo',str(root),'--workloads','A-zipf','C-zipf',
                  '--keys-millions','20','40','--repeat','2','--output-dir',str(output),*extra]
            with self.isolated(process), patch('common_tools.runner.memory_group',return_value=group), \
                    patch('common_tools.runner.swap_counts',side_effect=[(100,200),(107,211)]*8) as swaps:
                fig11.main(argv)
                self.assertEqual(swaps.call_count,16)
            self.assertEqual(phases,['reset.log','load.log','hold_open.log','run.log']*8)
            self.assertEqual(records,([20000000]*4+[40000000]*4)*2)
            with (output/'summary.csv').open() as stream: rows=list(csv.DictReader(stream))
            self.assertEqual([(r['repeat'],r['keys_millions'],r['workload']) for r in rows],
                             [(repeat,size,workload) for repeat in ('1','2')
                              for size in ('20','40') for workload in ('C-zipf','A-zipf')])
            for row in rows:
                self.assertEqual((row['swap_in_pages'],row['swap_out_pages']),('7','11'))
                self.assertEqual(row['latency_p99_ms'],'')
            row=rows[0]
            point=output/Path(row['run_directory']).parent
            with (point/'avg.csv').open() as stream: average=next(csv.DictReader(stream))
            self.assertEqual(average['repeat'],'1')
            self.assertEqual(average['swap_in_pages'],'7')
            self.assertFalse((output/'rocksdb-profile.json').exists())
            group.rmdir.assert_called_once()

    def test_fig16_exports_csv_without_launching_a_plotter(self):
        import fig16

        def process(argv, log, cwd, group=None, env=None):
            log.write_text('simulated')
            if log.name == 'run.log':
                (log.parent / 'run.csv').write_text(
                    'time_s,phase,throughput_rps,entries_total,entries_stale,pruning_successes,'
                    'idle_elapsed_s,idle_pruning_successes,idle_stale_ratio\n'
                    '1,busy,100000,5000,500,100,,,\n2,idle,,,,,1,10,0.04\n')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.inputs(root, 'stellardb')
            output = root / 'session'
            with self.isolated(process), patch('common_tools.backends.Backend.git_revision', return_value='mock'), \
                    patch('common_tools.runner.subprocess.run') as launch:
                fig16.main(['--repo', str(root), '--output-dir', str(output)])
                launch.assert_not_called()
            with (output / 'fig16.csv').open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([(r['distribution'], r['phase']) for r in rows],
                             [(dist, phase) for dist in ('zipf', 'unif') for phase in ('busy', 'idle')])
            self.assertFalse((output / 'fig16.png').exists())
            self.assertFalse((output / 'fig16.pdf').exists())

    def test_compare_resume_and_plot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / 'session'
            extra = self.inputs(root, 'rocksdb')
            library = root / 'libMixGraph.so'
            library.touch()
            interrupted = True
            runs = []

            def process(argv, log, cwd, group=None, env=None):
                nonlocal interrupted
                if log.name == 'reset.log':
                    log.write_text('simulated reset')
                    return
                db = log.relative_to(output).parts[0]
                if db == 'kvell' and interrupted:
                    interrupted = False
                    raise RuntimeError('simulated interruption')
                if log.name == 'run.log':
                    runs.append(db)
                if db == 'stellardb':
                    log.write_text('simulated main')
                    (log.parent / 'run.csv').write_text(
                        'time_s,throughput_rps,latency_avg_ms,latency_p99_ms\n100,1000000,0.1,0.9\n')
                elif db == 'splinterdb':
                    count = 100000000 if log.name == 'load.log' else 5000000
                    log.write_text('simulated driver')
                    log.with_suffix('.statistics').write_text(
                        f'total_operations: {count}\nmean_overall_throughput: 300000\nwall_clock_time: 10000000000\n')
                elif db == 'kvell':
                    log.write_text('(run_workload,12) [200000ms] DB_BENCH - Prefix Dist - '
                                   '100000000 requests (500000 req/s)\n# AVG - 100 us\n# 99p - 900 us\n')
                else:
                    log.write_text('[OVERALL], Throughput(ops/sec), 200000\n[OVERALL], RunTime(ms), 25000\n'
                                   '[READ], Operations, 5000000\n[READ], AverageLatency(us), 100\n'
                                   '[READ], 100, 5000000\n')

            args = ['--db', 'all', '--workloads', 'MixGraph', '--cache-gib', '2', '8',
                    '--repeat', '1', '--output-dir', str(output), *extra]
            with self.isolated(process), patch('common_tools.runner.validate_run', return_value={}), \
                    patch.object(splinterdb.Adapter, 'prepare_session'), \
                    patch.object(rocksdb.Adapter, 'mixgraph_library', library), \
                    patch('common_tools.backends.Backend.git_revision', return_value='mock'):
                with self.assertRaisesRegex(RuntimeError, 'simulated interruption'):
                    fig5_7_8.main(args)
                with patch.multiple(fig5_7_8, REPEAT=2, WORKLOADS=['C-zipf'], CACHE_GIB=[8]):
                    fig5_7_8.main(['--resume', str(output)])
            self.assertEqual(runs, ['stellardb']*2 + ['splinterdb']*2 + ['kvell']*2 + ['rocksdb']*2)
            self.assertFalse(list(output.glob('*.png')))
            self.assertFalse(list(output.glob('*.pdf')))
            with (output/'summary.csv').open() as stream:
                samples = list(csv.DictReader(stream))
            self.assertEqual(len(samples), 8)
            for sample in samples:
                self.assertTrue((output / sample['run_directory'] / 'result.json').exists())
            with (output/'fig7.csv').open() as stream:
                data = list(csv.DictReader(stream))
            self.assertEqual([float(r['throughput_ratio']) for r in data if r['db']=='stellardb'], [2, 2])
            with (output/'fig8.csv').open() as stream:
                self.assertEqual({r['db'] for r in csv.DictReader(stream)}, {'stellardb', 'kvell', 'rocksdb'})
            self.assertFalse((output/'fig5.csv').exists())
            subprocess.run([sys.executable, str(AE/'plot/plot7.py'), str(output)],
                           check=True, stdout=subprocess.PIPE)
            self.assertFalse((output/'fig8.png').exists())
            subprocess.run([sys.executable, str(output/'plot/plot8.py')],
                           check=True, stdout=subprocess.PIPE)
            for name in ('fig7.pdf', 'fig7.png', 'fig8.pdf', 'fig8.png'):
                self.assertGreater((output/name).stat().st_size, 0)

    def test_run_resume_retry_and_raw_results_for_each_database(self):
        for db in ('stellardb','kvell','splinterdb','rocksdb'):
            with self.subTest(db=db), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                extra=self.inputs(root,db)
                output=root/'session'
                calls=[]
                fail=True
                def process(argv,log,cwd,group=None,env=None):
                    nonlocal fail
                    calls.append(log.name)
                    if log.name=='reset.log':
                        log.write_text('simulated reset\n');return
                    if log.parent.name=='repeat_2' and fail:
                        fail=False
                        raise RuntimeError('simulated interruption')
                    if db=='stellardb':
                        log.write_text('simulated official main\n')
                        (log.parent/'run.csv').write_text('time_s,throughput_rps,latency_avg_ms,latency_p99_ms\n100,1000000,0.1,0.9\n')
                    elif db=='kvell':
                        log.write_text('(run_workload,12) [100000ms] YCSB C - Zipf - 100000000 requests (1000000 req/s)\n# AVG - 100 us\n# 99p - 900 us\n')
                    elif db=='splinterdb':
                        log.write_text('simulated driver\n')
                        log.with_suffix('.statistics').write_text('total_operations: 100000000\nmean_overall_throughput: 1000000\nwall_clock_time: 100000000000\n')
                    else:
                        self.assertEqual(env['CAPACITY'],str(8*2**30))
                        self.assertNotIn('ROCKSDB_DIRECT',env)
                        log.write_text('[OVERALL], Throughput(ops/sec), 1000000\n[OVERALL], RunTime(ms), 5000\n[READ], Operations, 5000000\n[READ], AverageLatency(us), 100\n[READ], 99thPercentileLatency(us), 900\n[READ], 100, 4950000\n[READ], 900, 50000\n')
                workload = 'MixGraph' if db=='rocksdb' else 'C-zipf'
                point_name = 'mixgraph_cache-8GiB_client_threads-120' if db=='rocksdb' else workload+'_cache-8GiB'
                argv=['--db',db,'--repo',str(root),'--workloads',workload,'--cache-gib','8','--repeat','2','--output-dir',str(output),*extra]
                with self.isolated(process):
                    with self.assertRaisesRegex(RuntimeError,'simulated interruption'):
                        fig5_7_8.main(argv)
                    with (output/'summary.csv').open() as stream:
                        self.assertEqual(len(list(csv.DictReader(stream))),1)
                    first=(output/point_name/'repeat_1/result.json').read_bytes()
                    fig5_7_8.main(['--resume',str(output)])
                    self.assertEqual((output/point_name/'repeat_1/result.json').read_bytes(),first)
                    config=json.loads((output/'config.json').read_text())
                    self.assertEqual(config['db'],db)
                    with (output/'summary.csv').open() as stream: rows=list(csv.DictReader(stream))
                    self.assertEqual(len(rows),2)
                    self.assertEqual(rows[1]['run_directory'],point_name+'/repeat_2/retry_1')
                    with (output/point_name/'avg.csv').open() as stream: average=next(csv.DictReader(stream))
                    self.assertEqual(float(average['throughput_rps']),1000000)
                    self.assertEqual(average['completed_repetitions'],'2')
                    number = 7 if db == 'rocksdb' else 5
                    self.assertTrue((output/f'fig{number}.csv').is_file())
                    self.assertTrue((output/f'plot/plot{number}.py').is_file())
                    self.assertTrue((output/'git-revision.txt').is_file())
                    self.assertTrue((output/'launcher-command.json').is_file())
                    run = output / rows[0]['run_directory']
                    steps = json.loads((run/'commands.json').read_text())
                    self.assertEqual(steps[-1]['phase'], 'run')
                    self.assertTrue(steps[-1]['argv'])
                    for name in ('sources', 'status.json', 'git-status.txt', 'source.diff', 'host.json'):
                        self.assertFalse((output/name).exists())
                    self.assertFalse((run/'command.txt').exists())
                    self.assertFalse((run/'command.json').exists())
                    if db=='splinterdb': self.assertEqual(rows[0]['latency_avg_ms'],'')
                    native = 'run.csv' if db=='stellardb' else 'run.statistics' if db=='splinterdb' else 'run.log'
                    with (output/rows[0]['run_directory']/native).open('a') as stream: stream.write('changed')
                    with self.assertRaisesRegex(RuntimeError,'Native measurement changed'):
                        fig5_7_8.main(['--resume',str(output),'--dry-run'])
                self.assertEqual(calls.count('reset.log'),3)


if __name__ == '__main__':
    unittest.main()

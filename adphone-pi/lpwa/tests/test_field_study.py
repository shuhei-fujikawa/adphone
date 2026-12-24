"""Audits are executable and fail rather than silently fixing bad input."""
import tempfile
import unittest
from pathlib import Path

from sim import field_data as F
from sim.field_panels import cap_table, paired, recall_table
from sim.field_report import fleet_review, inspect_posts
from sim.map_faults import run
from sim.recovery_matrix import after_restore, conditions, run_pair
from sim.process_audit import inspect
from sim.process_lab import run as process_run
from sim.day_audit import COLUMNS, check_day
from sim.map_day import Window


class FieldAudit(unittest.TestCase):
    def test_fixed_target_changes_only_tracks(self):
        from sim.fixed_target import SEEDS
        from sim.map_trial import deployment, WORKLOADS
        for seed in SEEDS:
            case = WORKLOADS["city_local"]
            a,local,posts,desks = deployment("city1000",case,seed)
            b,free,paired,book = deployment("roam1000",case,seed)
            self.assertEqual((a,posts,desks),(b,paired,book))
            self.assertEqual((len(posts),len(set(desks.values()))),(100,16))
            self.assertEqual(len(free.tracks),1000)
            self.assertEqual({k for k,t in free.tracks.items() if local.tracks[k]==t},
                             {a for a in desks if a%5==0})
            self.assertTrue(all(book[p.src]==p.target for p in paired))

    def test_extra_interval_requires_explicit_audit_profile(self):
        trial = dict(self.run_row,interval=120)
        report = dict(self.post,interval=120)
        with self.assertRaises(ValueError):
            F.validate(trial,[report])
        F.validate(trial,[report],intervals=(240,120))

    def test_fixed_target_reports_gains_and_losses_separately(self):
        from sim.fixed_target import tasks, check
        runs, posts = {}, {}
        for task,budget in tasks():
            k = (*task,budget)
            header = dict(zip(F.KEY,k,strict=True))
            r = dict.fromkeys(F.RUN,0)
            r.update(header,nodes=1000,desks=16,seconds=954,posts=100,desk180=1,
                     receivers180=1,receivers=1,pairs180=1,pairs=1,
                     p50_arrival_s=15.,p95_arrival_s=15.,p95_ack_s="")
            # One inventory-only reception. The faster setting changes which
            # submission succeeds but leaves the total number unchanged.
            items = []
            for src in range(1,101):
                row = dict.fromkeys(F.POST,"")
                hit = src==(1 if header["interval"]==240 else 2)
                row.update(header,src=src,mid=src+1,desk=F.assigned(header["case"],src),
                           switched=0,desk180=int(hit),directed180=0,ack180=0,arrival_s=15. if hit else "")
                items.append(row)
            F.validate(r,items,intervals=(60,120,240))
            runs[k], posts[k] = r,items
        rows = check(runs,posts)
        self.assertEqual(len(rows),18)
        self.assertEqual({(r["desk180_gain"],r["desk180_loss"]) for r in rows
                          if r["interval"]==60},{(3,3)})
        posts[k][0]["src"] += 16
        with self.assertRaises(ValueError):
            check(runs,posts)
        runs.pop(k)
        with self.assertRaises(ValueError):
            check(runs,posts)

    def test_desk_failure_counts_only_selected_recipients_and_keeps_trials_separate(self):
        control = [dict(case="town10000",seed=s,src=m,mid=m+1,sf=9,radius=200,budget60=4096,
                        interval=240,switched=0,desk=9375+m,desk180=int(m==1),ack180=0)
                   for s in (107,109) for m in (1,2)]
        altered = [dict(p,desk=9376,switched=int(p["src"]==2),
                        desk180=int(i==1),ack180=int(i==1)) for i,p in enumerate(control)]
        result = F.desk_load(altered,control)
        self.assertEqual((result["targeted"],result["max_for_one"],result["desk180_none"]),(2,2,1))
        self.assertEqual((result["desk180_gain"],result["desk180_loss"],
                          result["desk180_switched_gain"],result["desk180_neither"]),(1,2,1,1))
        self.assertEqual((result["ack180_gain"],result["ack180_loss"]),(1,0))
        with self.assertRaises(ValueError):
            F.desk_load(altered,control[::-1])
        with self.assertRaises(ValueError):
            F.desk_load(altered*2,control*2)
        with self.assertRaises(ValueError):
            F.district_panel({})

    def test_relay_search_matches_all_flags_and_previous_controls(self):
        from sim.relay_search import tasks, check, FLAGS
        runs, posts, flags = {}, {}, []
        for task,budget in tasks():
            k = (*task,budget)
            header = dict(zip(F.KEY,k,strict=True))
            search = int(header["mode"]=="search")
            r = dict.fromkeys(F.RUN,0)
            r.update(header,nodes=1000,desks=16,seconds=954,posts=100,legs=100+search,
                     retry=search,p50_arrival_s="",p95_arrival_s="",p95_ack_s="")
            items = []
            for src in range(1,101):
                row = dict.fromkeys(F.POST,"")
                row.update(header,src=src,mid=src+1,desk=F.assigned(header["case"],src),
                           switched=0,desk180=0,directed180=0,ack180=0)
                items.append(row)
                flags.append(dict(**{n:row[n] for n in FLAGS[:-1]}, handoff=search*(src==4)))
            F.validate(r,items)
            runs[k], posts[k] = r,items
        result = check(runs,posts,flags,runs,posts)
        self.assertEqual(sorted(r["handoffs"] for r in result),[0,0,3,3])
        with self.assertRaises(ValueError):
            check(runs,posts,flags+[flags[-1]])
        with self.assertRaises(ValueError):
            check(runs,posts,[dict(flags[0],handoff=1)]+flags[1:])
        with self.assertRaises(ValueError):
            check(runs,posts,[dict(flags[0],desk=888)]+flags[1:])
        with self.assertRaises(ValueError):
            check(runs,posts,flags,{k:dict(r,tx=22) for k,r in runs.items()},posts)

    def test_airtime_observer_includes_boundary_and_preserves_size(self):
        w=Window(3600)
        self.assertEqual(w.add(0,.01,75),(.01,75))
        self.assertEqual(w.add(3600,.72,120),(.73,195))
        self.assertEqual(w.add(3600.5,.11,101),(.83,221))

    def test_sustained_day_requires_entire_hourly_series_and_correct_restart_labels(self):
        series=[]
        for i in range(26):
            mode="durable"
            phase="warm" if i==0 else "drain" if i==25 else ("direct","first","second","rush")[(i-1)//6]
            n=0 if i in (0,25) else 300 if i>18 else 150
            restarts=int(i in (4,10,16,22))
            row=dict.fromkeys(COLUMNS,0)
            row.update(mode=mode,seed=17,hour=i,phase=phase,posts=n,expired=n,
                       restarts=restarts,restored=10*restarts)
            series.append(row)
        check_day(series)
        with self.assertRaises(ValueError):
            check_day(series[1:])
        series[4]["restored"]=0
        with self.assertRaises(ValueError):
            check_day(series)

    def test_independent_stations_drop_duplicate_frames_after_relay_change(self):
        data=process_run(["change"],17)
        _,run_info,details=inspect(data)
        self.assertEqual(run_info["processes"],4)
        self.assertGreater(run_info["replayed"],0)
        self.assertTrue(0<details[0]["directed_s"]<details[0]["receipt_s"]<180)
        self.assertTrue(any(leg[1:]==[4,3,"report"] for leg in data["paths"]))
        data["replayed"]-=1
        with self.assertRaises(ValueError):
            inspect(data)

    def test_independent_desk_restart_recovers_charges_before_copy(self):
        data=process_run(["restart"],17)
        _,_,details=inspect(data)
        self.assertGreater(details[0]["restored_charges"],0)
        self.assertTrue(0<details[0]["regained_s"]<155)
        data["restarts"][0]["after"]["cached"]=1
        with self.assertRaises(ValueError):
            inspect(data)

    def test_recovery_extension_only_changes_r1_and_keeps_group_load(self):
        groups=conditions()
        self.assertEqual(len(groups),10)
        c = next(d for d in groups if d["condition"]=="E2-T4-R0060-M4")
        before,after = run_pair(c,1)
        self.assertEqual(before["traffic_sha256"],after["traffic_sha256"])
        self.assertNotEqual(before["definition_sha256"],after["definition_sha256"])
        self.assertEqual(after["posts"]+after["group_messages"],60)
        self.assertGreater(after["group_messages"],0)
        self.assertIsNone(after["within120_of_reconnect"])

    def test_recovery_excludes_outside_isolation_and_counts_misses(self):
        c = next(d for d in conditions() if d["condition"]=="E2-T2-D0600-M4")
        messages = [dict(sent_at=s,latency=t,dest=4) for s,t in
                    [(179,602),(180,600),(190,709),(193,708),(195,None),(199,10),(780,2)]]
        data = after_restore(c,dict(fault_start=180,messages=messages))
        self.assertEqual(data,dict(during_cut=5,before_end=1,after_cut=3,
                                   within120_of_reconnect=2,sum_wait_s=240))

    def setUp(self):
        self.run_row = dict.fromkeys(F.RUN,0)
        self.run_row.update(case="one1000", mode="dispatch", seed=83, sf=9, radius=200,
                            interval=240,budget60=4096,nodes=1000,posts=1,desks=16,seconds=1079,
                            desk180=1,directed180=1,ack180=1,receivers180=2,receivers=2,pairs=2,
                            pairs180=2,p50_arrival_s=2.,p95_arrival_s=2.,p95_ack_s=4.)
        self.post = {k:self.run_row.get(k,"") for k in F.POST}
        self.post.update(src=1,mid=2,desk=985,arrival_s=2.,ack_s=4.,path="1-10-985",start_s=180.2,
                         links=2,moving_m=182.,snapshot_m=181.,optimal_links=1,optimal_m=172.,excess_m=9.)

    def test_missing_receipts_switched_identity_and_non_simple_path(self):
        F.validate(self.run_row,[self.post])
        for patch in (dict(desk=986),dict(path="1-1-985"),dict(switched=1),
                      dict(ack_s=.1),dict(desk180=0), dict(arrival_s=""),dict(ack_s=181),
                      dict(optimal_m=183),dict(links=3),dict(seed=89),dict(mid=4)):
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                F.validate(self.run_row,[self.post|patch])
        for patch in (dict(all_addr=1),dict(max_raw=191),dict(peak_bytes60=4097),dict(ack180=0)):
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                F.validate(self.run_row|patch,[self.post])

    def test_summary_excludes_author_of_single_notice(self):
        k=F.key(self.run_row)
        data=F.summarize({k:self.run_row},{k:[self.post]})[0]
        self.assertEqual((data["stations"],data["opportunities"]),(999,999))
        self.assertEqual((data["auditable"],data["shortest_links"],data["p95_excess_m"]),(1,0,9.))

    def test_reject_unmatched_caps_and_reboots_and_unfiltered_fleet(self):
        with self.assertRaises(ValueError):
            cap_table([],[])
        with self.assertRaises(ValueError):
            recall_table([],[])
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/"fleet.json"
            file.write_text('{"synthetic":true,"gps":"not accepted"}',encoding="utf8")
            with self.assertRaises(ValueError):
                fleet_review(file)

    def test_route_inspector_uses_original_and_actual_desk_and_no_real_locations(self):
        row = self.run_row | dict(mode="retain",switched=1)
        post = self.post | dict(mode="retain",switched=1,desk=986,path="1-10-986")
        F.validate(row,[post])
        k=F.key(row)
        data=inspect_posts({k:row},{k:[post]},[],[])
        self.assertEqual(data["packets"],[[[1,986,985,2.,4.,"1-10-986",182.,181.,1,172.]]])
        with self.assertRaises(ValueError):
            inspect_posts({k:row},{k:[post|dict(mid=0)]},[],[])

    def test_repeats_must_be_identical_and_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs=[]
            for i in range(3):
                folder=Path(tmp)/str(i)
                folder.mkdir()
                F.save(folder/"runs.csv",[self.run_row | dict(tx=int(i==2))],F.RUN)
                F.save(folder/"posts.csv",[self.post],F.POST)
                runs.append(folder)
            self.assertEqual(F.merge(runs[:2])[2],1)
            with self.assertRaises(ValueError):
                F.merge(runs)
            with self.assertRaises(ValueError):
                F.validate(self.run_row,[self.post,self.post])
            with self.assertRaises(ValueError):
                F.validate(self.run_row,[])

    def test_unknown_columns_and_non_finite_times_are_not_exported(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i,patch in enumerate((dict(gps="not allowed"),dict(ack_s=float("inf")),
                                      dict(arrival_s=float("nan")))):
                file=Path(tmp)/(str(i)+".csv")
                F.save(file,[self.post|patch])
                with self.assertRaises(ValueError):
                    list(F.read(file,F.POST))

    def test_interval_pairs_seeds_instead_of_individual_messages(self):
        rows=[dict(seed=s,value=s) for s in range(1,12)]
        second=[r|dict(value=r["value"]+2) for r in rows]
        same = paired("test",rows,second,lambda r:r["value"],draws=100)
        self.assertEqual((same["mean"],same["lower"],same["upper"]),(2,2,2))
        with self.assertRaises(ValueError):
            paired("test",rows,second[::-1],lambda r:r["value"],draws=100)

    def test_isolation_and_restart_are_not_receipts_or_durable_storage(self):
        for mode in ("quiet","dispatch","community","contact"):
            cut=run("isolated",mode,1)
            self.assertEqual((cut["desk180"],cut["ack180"],cut["retained210"]),(0,0,0))
            self.assertEqual(run("sender_restart",mode,1)["ack180"],0)
            restarted=run("desk_restart",mode,1,60)
            self.assertEqual((restarted["desk180"],restarted["retained210"]),(1,0))

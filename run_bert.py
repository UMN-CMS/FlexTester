#from argparse import ArgumentParser
from datetime import datetime, timedelta
from fit_bert_tmp import FitData
from wagoneer import Wagon
from Test import Test
from pathlib import Path
import os
import json
import re
import shutil
from tempfile import mkdtemp

#parser = ArgumentParser()
#
#parser.add_argument("-m", "--module", action="store", type=int, dest="module", help="Module to use PRBS for bit error rate test", default=None)
#parser.add_argument("-o", "--output", action="store", type=str, dest="output", help="Output file name/path for BER data", default="scans/BERT.csv")
#parser.add_argument("--long", action="store_true", dest="long", help="Run long BER scan (iskip required)", default=False)
#parser.add_argument("--delayskip", action="store", type=int, dest="iskip", help="Skip for delay (0 to 425)", default=1)
#parser.add_argument("--nbits", action="store", type=float, dest="nbits", help="Number of bits to collect for long scan (1e12 by default)", default=1e12)
#
#args = parser.parse_args()
class BERT(Test):
    MAX_ATTEMPTS = 3
    MIN_EYE_OPENING = 150
    MAX_MIDPOINT_ERRORS = 0

    def __init__(self, conn, board_sn=-1, tester=''):
        self.info_dict = {'name': "Flex Cable Bit Error Rate Test", 'board_sn': board_sn, 'tester': tester}
        self.conn = conn
        # Auto-detect cable type (FBH vs FFH) from barcode serial number
        self.cable_config = self.get_cable_config(str(board_sn))
        Test.__init__(self, self.bert, self.info_dict, conn, output=Path.home() / 'BERT.csv', iskip=self.cable_config['iskip'], nbits=1e8, module=1)

    def get_cable_config(self, board_sn):
        """
        Auto-detect cable type (FBH or FFH) from barcode serial number
        and return the appropriate BERT configuration.

        # BERT link name mapping (index -> schematic name):
        #   0: TRIG_1 + TRIG_2      (Trigger links 1,2)
        #   1: TRIG_3 + TRIG_4      (Trigger links 3,4)
        #   2: DAQ_1 + DAQ_2        (DAQ links 1,2)
        #   3: CLK320 + FC          (320MHz clock + fast command)
        #   4: SCA_CLK + SCA_IN     (SCA clock + SCA input)
        #   5: ROC2_DAQ_1 + SCA_OUT (ROC2 DAQ link 1 + SCA output) [FFH only]
        #   6: ROC2_DAQ_2 + FC2     (ROC2 DAQ link 2 + fast command 2) [FFH only]
        #   7: CLK320_2 + CLK320_2  (320MHz clock 2) [FFH only]
        #
        FBH (Front/Back Hadronic) - 5 active e-links (channels 0-4), iskip=1
        FFH (Front/Forward Hadronic) - 8 active e-links (channels 0-7), iskip=1
        """
        if 'FFH' in board_sn.upper():
            # Front/Forward Hadronic cable configuration
            config = {
                'cable_type': 'FFH',
                'invert_map': [1, 1, 0, 0, 1, 0, 1, 0],
                'scan_mask': [False, True, True, True, True, True, True, True, True],
                'link_names': ['TRIG_1 + TRIG_2', 'TRIG_3 + TRIG_4', 'DAQ_1 + DAQ_2', 'CLK320 + FC', 'SCA_CLK + SCA_IN', 'ROC2_DAQ_1 + SCA_OUT', 'ROC2_DAQ_2 + FC2', 'CLK320_2 + CLK320_2'],
                'iskip': 1,
            }
        elif 'FBH' in board_sn.upper():
            # Front/Back Hadronic cable configuration
            config = {
                'cable_type': 'FBH',
                'invert_map': [1, 1, 0, 0, 1, 0, 0, 0],
                'scan_mask': [False, True, True, True, True, True, False, False, False],
                'link_names': ['TRIG_1 + TRIG_2', 'TRIG_3 + TRIG_4', 'DAQ_1 + DAQ_2', 'CLK320 + FC', 'SCA_CLK + SCA_IN'],
                'iskip': 1,
            }
        else:
            # Default to FBH if cable type cannot be determined
            print("WARNING: Could not determine cable type from barcode '{}', defaulting to FBH".format(board_sn))
            config = {
                'cable_type': 'FBH',
                'invert_map': [1, 1, 0, 0, 1, 0, 0, 0],
                'scan_mask': [False, True, True, True, True, True, False, False, False],
                'link_names': ['TRIG_1 + TRIG_2', 'TRIG_3 + TRIG_4', 'DAQ_1 + DAQ_2', 'CLK320 + FC', 'SCA_CLK + SCA_IN'],
                'iskip': 1,
            }

        print("Detected cable type: {}".format(config['cable_type']))
        return config

    def bert(self, **kwargs):

        self.passing_criteria = {
            'min_fit_eo': self.MIN_EYE_OPENING,
            'max_midpoint_errors': self.MAX_MIDPOINT_ERRORS,
        }

        self.scans = []
        self.crossovers = []
        self.wagon = Wagon()
        self.mod = kwargs['module']

        self.invert_map = self.cable_config['invert_map']

        self.reset_zeros()
        self.set_inverts()
        #self.setup_links(self.info_dict['board_sn'])
        self.set_prbs(1)

        return self.run_attempts(kwargs['iskip'], kwargs['nbits'], kwargs['output'])

    def report(self, message):
        print(message)
        self.conn.send(message)

    def make_archive(self):
        serial = re.sub(r"[^A-Za-z0-9_-]", "_", str(self.info_dict['board_sn']))
        root = Path.home() / "FlexTest" / "FlexCableTesting" / "bert_scans" / serial
        try:
            root.mkdir(parents=True, exist_ok=True)
            prefix = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ-")
            return Path(mkdtemp(prefix=prefix, dir=str(root)))
        except OSError as exc:
            self.report("WARNING: Cannot archive BERT scans: {}".format(exc))
            return None

    def failure_reason(self, result):
        if result.get("Failure Reason"):
            return result["Failure Reason"]
        width = result.get("Eye Opening", -999)
        errors = result.get("Midpoint Errors", -999)
        if not (width >= 0 and errors >= 0):
            return "Invalid fit"
        reasons = []
        if width < self.passing_criteria['min_fit_eo']:
            reasons.append("eye opening {}".format(width))
        if errors > self.passing_criteria['max_midpoint_errors']:
            reasons.append("{} midpoint errors".format(errors))
        return ", ".join(reasons)

    def run_attempts(self, iskip, nbits, output):
        max_attempts = self.MAX_ATTEMPTS
        names = self.cable_config['link_names']
        if not names or len(names) != sum(self.cable_config['scan_mask']):
            raise ValueError("BERT link names and scan mask disagree")
        previous_no_zero = set()
        archive = self.make_archive()
        if archive:
            self.report("BERT scans: {}".format(archive))

        for attempt in range(1, max_attempts + 1):
            self.report("BERT attempt {}/{}".format(attempt, max_attempts))
            self.run_long_scan(iskip, nbits, output)
            if archive:
                scan_path = archive / "attempt-{}.csv".format(attempt)
                try:
                    shutil.copyfile(output, scan_path)
                except OSError as exc:
                    self.report("WARNING: Cannot save scan: {}".format(exc))

            fit = FitData(output, self.conn, scan_mask=self.cable_config['scan_mask'],
                          iskip=iskip, link_names=names)
            results = fit.get_results()
            # Each attempt must pass on its own, including every configured link.
            links = {}
            failures = {}
            no_zero = set()
            for i, name in enumerate(names):
                result = results[i] if i < len(results) else FitData.failed_fit("Missing link")
                links[name] = result
                reason = self.failure_reason(result)
                if reason:
                    failures[name] = reason
                    if result.get("Minimum Errors", 0) > 0:
                        no_zero.add(name)
            persistent = previous_no_zero & no_zero
            previous_no_zero = no_zero
            passed = not failures
            if archive:
                record = dict(self.info_dict, attempt=attempt, passed=passed,
                              test_data=links, passing_criteria=self.passing_criteria,
                              failures=failures, persistent_no_zero=sorted(persistent))
                try:
                    scan_path.with_suffix(".json").write_text(json.dumps(record, indent=2))
                except OSError as exc:
                    self.report("WARNING: Cannot save fit results: {}".format(exc))

            if passed:
                self.report("BERT passed on attempt {}".format(attempt))
                break
            for name, reason in failures.items():
                self.report("BERT attempt {} failed on {}: {}".format(attempt, name, reason))
            if persistent:
                self.report("Stopping: no zero-error delay on two consecutive scans for " +
                            ", ".join(sorted(persistent)))
                break
            if attempt < max_attempts:
                self.report("Retrying all links")
        if not passed:
            self.report("BERT failed after {} attempts".format(attempt))
        self.conn.send("Done.")
        return passed, {'test_data': links, 'passing_criteria': self.passing_criteria}

    def reset_zeros(self):
        ZERO_MODE = 7
        for i in range(0, int(self.wagon.ntx)):
            self.wagon.set_tx_mode(i, ZERO_MODE)

    def set_prbs(self, tx):
        PRBS = 1
        self.wagon.set_prbs_len(10000000)
        for i in range(0, int(self.wagon.ntx)):
            self.wagon.set_tx_mode(i, PRBS)
        

    def setup_links(self, board_sn):
        self.link_dict = self.get_links(board_sn)
        self.set_crosspoint(self.link_dict)
        self.set_inverts()

    def set_inverts(self):
        for (i,inv) in enumerate(self.invert_map):
            if inv == 1:
                self.wagon.set_invert(i)
            else:
                self.wagon.clear_invert(i)

    def set_crosspoint(self, link_dict):
        for mod in link_dict.keys():
            print("python3 HwInterface/wagon_set_crosspoint.py --module {} --outputs {} {} {} {}".format(mod, link_dict[mod][0], link_dict[mod][1], link_dict[mod][2], link_dict[mod][3]))
            os.system("python3 HwInterface/wagon_set_crosspoint.py --module {} --outputs {} {} {} {}".format(mod, link_dict[mod][0], link_dict[mod][1], link_dict[mod][2], link_dict[mod][3]))

        #This should work but there is a weird python version thing going on that I can't solve right now
        '''for mod in range(0,3):
            self.cp.config(mod)
            for ii in range(0,4):
                self.cp.program_output(ii, 2)
        '''

    #def run_test(self, iskip):
    #    return self.wagon.scan(iskip)

    def get_links(self, board_sn="3205WEDBG100001", cfg_path = None):
        self.subtype = board_sn[4:-5]
        print(self.subtype)

        if cfg_path is not None:
            with open(cfg_path, "r") as json_file:
                data = json.load(json_file)
            json_file.close()

            self.wag_info = data[self.subtype]

            link_dict = {}
        
        for mod in range(1,self.wag_info["NumMod"]+1):
            inputs = self.wag_info["Mod{}".format(mod)]["Inputs"]
            outputs = self.wag_info["Mod{}".format(mod)]["Outputs"]

            nin = len(inputs.keys())
            nout = len(outputs.keys())

            if nin == 1:
                link_dict[str(mod)] = [inputs.keys()[0], inputs.keys()[0], inputs.keys()[0], inputs.keys()[0]]
            elif nin == 2:
                link_dict[str(mod)] = [inputs.keys()[0], inputs.keys()[0], inputs.keys()[1], inputs.keys()[1]]
            elif nin == 3:
                link_dict[str(mod)] = [inputs.keys()[0], inputs.keys()[1], inputs.keys()[2], inputs.keys()[2]]

        print(link_dict)
        return link_dict

    def run_long_scan(self, iskip=1, max_bit=1e8, output=""):
        i_bit = 0
        BIT_PER_SCAN = 100000008
        self.long_scan = []
        start = datetime.now()
        i = 1
        while i_bit < max_bit:
            self.conn.send("Running scan {} of {}".format(i, int(max_bit/BIT_PER_SCAN)+1))
            
            
            # Long process that prints all of the numbers to the server console
            # Approx. 30 seconds to complete
            self.conn.send("Wait 30 seconds until this stage is complete...")
            current_scan = self.wagon.scan(iskip)

            self.conn.send("30 second stage complete")



            self.sum_scans(current_scan)
       
            i_bit += BIT_PER_SCAN

            total_rt = datetime.now() - start
            avg_rt = (datetime.now() - start) / i
            end_time = datetime.now() + avg_rt * (int(max_bit/BIT_PER_SCAN)+1 - i) 
            time_change = timedelta(hours=5)
        
            self.long_scan_to_csv(iskip, output)

            self.conn.send("Total Runtime: {} \t Runtime Per Scan: {} \t Estimated Ending Time: {}".format(total_rt, avg_rt, end_time - time_change)) 
            i += 1

    def sum_scans(self, scan):
        if self.long_scan == []:
            self.long_scan = scan
        else:
            for i in range(0, len(scan)):
                new_list = [scan[i],self.long_scan[i]]
                self.long_scan[i] = [sum(ber) for ber in zip(*new_list)]

    def parse_scan(self, scan, iskip):
        crossovers = {"delayStep": iskip}
        for (i, fi) in enumerate(scan):
            co1 = []
            co2 = []
            start = 0
            end = 425
            last = -1
            for (j,ber) in enumerate(fi):
                if ber != 0 and last == -1:
                    last = ber
                    start = j
                elif ber == 0 and last != -1:
                    end = j-1
                    if co1 == []:
                        co1 = [start, end]
                    else:
                        co2 = [start, end]
                    last = -1

            crossovers["link{}".format(i)] = [co1, co2]

        return crossovers
                
    def long_scan_to_csv(self, iskip, output):
        
        self.conn.send("Beginning to map to csv...")
        to_csv = map(list, zip(*self.long_scan))

        with open(output, 'w') as f:
            for (i, line) in enumerate(to_csv):
                out = "{0: <8}".format(i*iskip)
                for word in line:
                    out += "{0: <13}".format(word)
                f.write(out + "\n")
                


        f.close()

    def print_qp_info(self, co_info):
        self.conn.send("\n")
        self.conn.send("\n")
        self.conn.send("-------------------------------")
        self.conn.send("Delay Step Size: {}".format(co_info["delayStep"]))
        self.conn.send("-------------------------------")
        self.conn.send("\n")
        for i in range(0,9):
            self.conn.send("Printing Crossover info for Link {}".format(i))
            self.conn.send("-----------------------------------")
            co1 = co_info["link{}".format(i)][0]
            co2 = co_info["link{}".format(i)][1]
            if co1 == [] or co2 == []:
                self.conn.send("Oops! Something went wrong on this link, check connections\n")
                continue
            self.conn.send("Quiet Period Length: {} ".format(co_info["delayStep"] * (co2[0] - co1[1])))
            self.conn.send("Cross Over Length: {} \n".format(co_info["delayStep"] * max(co1[1] - co1[0], co2[1] - co2[0])))
            

#BERT(args.output, args.iskip, args.nbits, args.module)

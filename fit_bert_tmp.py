#!/usr/bin/python
from math import sqrt, isnan, isfinite
from scipy.optimize import curve_fit
from scipy.special import erf
from pandas import read_csv

class FitData:
    
    def __init__(self, path_data, conn, scan_idx=-1, num_scan=-1, scan_mask=None, iskip=1, link_names=None):
        self.all_data = read_csv(path_data, header=None, sep=r'\s+')
        self.path = path_data
        self.num_scan = num_scan        
        self.scan_idx = scan_idx
        self.conn = conn
        self.iskip = iskip
        self.link_names = link_names if link_names is not None else []

        self.results = []
        if self.scan_idx != -1:
            self.single_scan = self.get_one_scan(self.scan_idx)
            self.results.append(self.do_fit(scan_idx, self.single_scan))
        elif scan_mask is not None:
            for i, enabled in enumerate(scan_mask):
                if not enabled:
                    continue
                index = len(self.results)
                name = self.link_names[index] if index < len(self.link_names) else "ELINK_{}".format(i)
                print("Fitting {}...".format(name))
                self.conn.send("Fitting {}...".format(name))
                if i in self.all_data.columns:
                    result = self.do_fit(i, self.get_one_scan(i))
                else:
                    result = self.failed_fit("Missing scan column")
                result["Module"] = enabled
                self.results.append(result)

    def get_results(self):
        return self.results

    @staticmethod
    def failed_fit(reason):
        return {"Eye Opening": -999, "Midpoint": -999, "Midpoint Errors": -999,
                "Failure Reason": reason}

    def do_fit(self, scan_idx, scan):
        scan = self.invert_check(scan)
        counts = scan['ydata']
        if not counts or any(not isfinite(y) or y < 0 or y != int(y) for y in counts):
            return self.failed_fit("Invalid error counts")
        minimum = int(min(counts))
        if minimum > 0:
            result = self.failed_fit("No zero-error delay (minimum {})".format(minimum))
            result["Minimum Errors"] = minimum
            return result

        peaks = self.get_peaks(scan)
        if len(peaks) < 2:
            return self.failed_fit("Fewer than two supported peaks")

        guess = self.get_guess(scan, peaks)
        window = self.pad_scan(self.trim_scan(scan, *peaks), 50)
        params = self.fit_scan(window, 0, guess)
        if params is None or not all(isfinite(v) for v in params):
            return self.failed_fit("Eye fit did not converge")

        # Padding is for the fit only. Always check a measured delay.
        left, _, _, right, _, _ = params
        mid = self.iskip * round((left + right) / (2 * self.iskip))
        if not (left < right and peaks[0] < mid < peaks[1] and mid in scan['xdata']):
            return self.failed_fit("Invalid fitted eye or unmeasured midpoint")
        width = round(right - left)
        print("Eye opening: {}".format(width))
        return {"Eye Opening": width, "Midpoint": mid,
                "Midpoint Errors": int(counts[scan['xdata'].index(mid)])}

    def invert_check(self, scan):
        # If the line needs to be inverted, we can simply invert the data by subtraction

        temp_ydata = scan["ydata"]
        temp_xdata = scan["xdata"]

        if 240000008 in temp_ydata:
            temp_ydata = [240000008 - x for x in temp_ydata]

        scan['ydata'] = temp_ydata
        scan['xdata'] = temp_xdata

        return scan

    def get_one_scan(self, iscan):
        return {'xdata': self.all_data[0].tolist(),
                'ydata': self.all_data[iscan].tolist()}

    def get_guess(self, scan, maxes):
        max_y = max(scan['ydata'])
        return [maxes[0], 5, max_y, maxes[1], 5, max_y]

    def plot_residuals(self, scan, fit_params, ax):
        res = []
        for (x,y) in zip(scan['xdata'], scan['ydata']):
            val = (y - self.fit_func(x, *fit_params)) / sqrt(self.fit_func(x, *fit_params))
            if isnan(val):
                val = 0
            res.append(val)
        ax.scatter(scan['xdata'], res, s=10)

    def get_peaks(self, scan):
        # Compare separate nonzero regions to the strongest peak.
        # Only select peaks supported by at least two half-height samples.
        # The raw data remain unchanged for fitting and error counting.
        counts = scan['ydata']
        if not counts:
            return []
        half_height = max(counts) / 2.0
        bumps = []
        start = 0
        for end in range(len(counts) + 1):
            if end < len(counts) and counts[end] > 0:
                continue
            if sum(y >= half_height for y in counts[start:end]) >= 2:
                peak = max(range(start, end), key=counts.__getitem__)
                bumps.append(scan['xdata'][peak])
            start = end + 1

        if len(bumps) < 2:
            return []

        if len(bumps) == 2:
            return bumps

        # Preserve the original tie-break for multiple substantial peaks.
        min_gap = float('inf')
        best = [bumps[0], bumps[1]]
        for i in range(len(bumps) - 1):
            gap = bumps[i+1] - bumps[i]
            if gap < min_gap:
                min_gap = gap
                best = [bumps[i], bumps[i+1]]
        return best


    def get_window(self, scan):
        start = scan['ydata'].index(max(scan['ydata'][:len(scan['ydata'])//2]))
        end = scan['ydata'].index(max(scan['ydata'][len(scan['ydata'])//2:]))
        if start <= 50:
            start = scan['ydata'].index(max(scan['ydata'][50:len(scan['ydata'])//2 + 50]))
            end = scan['ydata'].index(max(scan['ydata'][len(scan['ydata'])//2 + 50:]))

        if start == end:
            end = 499

        return start, end

    def trim_scan(self, scan, xmin, xmax):
        min_idx = scan['xdata'].index(xmin)
        max_idx = scan['xdata'].index(xmax)
        return {'xdata': scan['xdata'][min_idx:max_idx], 'ydata': scan['ydata'][min_idx:max_idx]}

    
    def pad_scan(self, scan, pad):

        iskip = scan['xdata'][1] - scan['xdata'][0]

        start = scan['xdata'][0]
        end = scan['xdata'][-1]

        front_y_padding = [max(scan['ydata'][:len(scan['ydata'])//2]) for i in range(pad)]
        back_y_padding = [max(scan['ydata'][len(scan['ydata'])//2:]) for i in range(pad)]
        
        front_x_padding = [i for i in range(start - pad*iskip, start, iskip)]
        back_x_padding = [i for i in range(end, end + pad*iskip, iskip)]

        return {'xdata': front_x_padding + scan['xdata'] + back_x_padding, 'ydata': front_y_padding + scan['ydata'] + back_y_padding}

    def normalize_scan(self, scan):
        return {'xdata': scan['xdata'], 'ydata': [x / max(scan['ydata']) for x in scan['ydata']]}
        

    def fit_func(self, x, x1, w1, TD1, x2, w2, TD2):
        return TD1 * (1 - (1 + erf((x - x1) / w1))/2) + TD2 * (1 + erf((x-x2) / w2))/2

    def fit_scan(self, scan, i_fit, guess):
#        print("In fit_bert_tmp.py: fit_scan")
        try:
            params, _ = curve_fit(self.fit_func, scan['xdata'], scan['ydata'], p0 = guess, maxfev=5000)        
        except (RuntimeError, ValueError, FloatingPointError, OverflowError) as exc:
            print("Eye fit failed: {}".format(exc))
            return None
        if i_fit == 0:
            return params
        else:
            params = self.fit_scan(scan, i_fit - 1, params)

        return params

#parser = ArgumentParser(description='Run fit on rising and falling edge for Wagon bit error rate data')
#parser.add_argument('-i', '--input', action="store", type=str, dest="input", default="", help='Input path containing BER csv file')
#parser.add_argument('-n', '--numscan', action="store", type=float, dest="num_scan", default=0.0, help='Number of Bits Scanned')
#parser.add_argument('--all', action="store_true", dest="do_all", default=False, help='Run fit for all scans in file')
#parser.add_argument('--scan_idx', action="store", dest="scan_idx", type=int, default=-1, help='Index of elink to fit (None if fitting all)')

#args = parser.parse_args()
if __name__ == "__main__":
    FitData("BERT.csv", do_all=True)



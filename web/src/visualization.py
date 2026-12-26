from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator


def plot_safety_trends(trends, save_path):
    """Saves a chart of incidents per month to save_path."""
    # Figure instead of pyplot: pyplot isn't safe when requests run at the same time
    figure = Figure(figsize=(10, 4.5), layout='constrained')
    axes = figure.subplots()
    axes.plot(trends.index.to_timestamp(), trends.to_numpy(), marker='o', color='#17191b')
    axes.set_ylabel('Incidents')
    axes.set_ylim(bottom=0)
    axes.yaxis.set_major_locator(MaxNLocator(integer=True))
    locator = AutoDateLocator(minticks=1)
    axes.xaxis.set_major_locator(locator)
    axes.xaxis.set_major_formatter(ConciseDateFormatter(locator))
    axes.grid(True, axis='y', alpha=0.3)
    axes.spines[['top', 'right']].set_visible(False)
    figure.savefig(save_path, dpi=150)

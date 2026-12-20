using System;
using System.Windows;
using System.Windows.Controls;

namespace Aurelia.Controls
{
    /// <summary>
    /// Lays its children out in equal-width columns, as many as fit at <see cref="MinColumnWidth"/>
    /// (capped at <see cref="MaxColumns"/>), wrapping into rows. Each row is as tall as its
    /// tallest child, and every child in a row is stretched to that height.
    /// </summary>
    public class ResponsiveGrid : Panel
    {
        public static readonly DependencyProperty MinColumnWidthProperty = DependencyProperty.Register(
            nameof(MinColumnWidth), typeof(double), typeof(ResponsiveGrid),
            new FrameworkPropertyMetadata(240.0, FrameworkPropertyMetadataOptions.AffectsMeasure));

        public double MinColumnWidth
        {
            get => (double)GetValue(MinColumnWidthProperty);
            set => SetValue(MinColumnWidthProperty, value);
        }

        public static readonly DependencyProperty MaxColumnsProperty = DependencyProperty.Register(
            nameof(MaxColumns), typeof(int), typeof(ResponsiveGrid),
            new FrameworkPropertyMetadata(0, FrameworkPropertyMetadataOptions.AffectsMeasure));

        /// <summary>0 means no limit.</summary>
        public int MaxColumns
        {
            get => (int)GetValue(MaxColumnsProperty);
            set => SetValue(MaxColumnsProperty, value);
        }

        public static readonly DependencyProperty ColumnSpacingProperty = DependencyProperty.Register(
            nameof(ColumnSpacing), typeof(double), typeof(ResponsiveGrid),
            new FrameworkPropertyMetadata(12.0, FrameworkPropertyMetadataOptions.AffectsMeasure));

        public double ColumnSpacing
        {
            get => (double)GetValue(ColumnSpacingProperty);
            set => SetValue(ColumnSpacingProperty, value);
        }

        public static readonly DependencyProperty RowSpacingProperty = DependencyProperty.Register(
            nameof(RowSpacing), typeof(double), typeof(ResponsiveGrid),
            new FrameworkPropertyMetadata(12.0, FrameworkPropertyMetadataOptions.AffectsMeasure));

        public double RowSpacing
        {
            get => (double)GetValue(RowSpacingProperty);
            set => SetValue(RowSpacingProperty, value);
        }

        private int columns = 1;
        private double[] rowHeights = Array.Empty<double>();

        private int VisibleCount()
        {
            int n = 0;
            foreach (UIElement child in InternalChildren)
            {
                if (child.Visibility != Visibility.Collapsed) n++;
            }
            return n;
        }

        private double ColumnWidth(double width) =>
            Math.Max(0, (width - ColumnSpacing * (columns - 1)) / columns);

        protected override Size MeasureOverride(Size availableSize)
        {
            double width = double.IsInfinity(availableSize.Width)
                ? MinColumnWidth * Math.Max(1, MaxColumns)
                : availableSize.Width;

            int fit = (int)Math.Floor((width + ColumnSpacing) / (MinColumnWidth + ColumnSpacing));
            columns = Math.Max(1, MaxColumns > 0 ? Math.Min(fit, MaxColumns) : fit);

            int count = VisibleCount();
            int rows = count == 0 ? 0 : (count + columns - 1) / columns;
            rowHeights = new double[rows];

            double colWidth = ColumnWidth(width);
            int i = 0;

            foreach (UIElement child in InternalChildren)
            {
                if (child.Visibility == Visibility.Collapsed)
                {
                    child.Measure(new Size(0, 0));
                    continue;
                }

                child.Measure(new Size(colWidth, double.PositiveInfinity));
                int row = i / columns;
                rowHeights[row] = Math.Max(rowHeights[row], child.DesiredSize.Height);
                i++;
            }

            double height = 0;
            foreach (double h in rowHeights) height += h;
            height += Math.Max(0, rows - 1) * RowSpacing;

            return new Size(double.IsInfinity(availableSize.Width) ? width : availableSize.Width, height);
        }

        protected override Size ArrangeOverride(Size finalSize)
        {
            double colWidth = ColumnWidth(finalSize.Width);
            double y = 0;
            int i = 0;
            int currentRow = 0;

            foreach (UIElement child in InternalChildren)
            {
                if (child.Visibility == Visibility.Collapsed)
                {
                    continue;
                }

                int row = i / columns;
                int col = i % columns;

                if (row != currentRow)
                {
                    y += rowHeights[currentRow] + RowSpacing;
                    currentRow = row;
                }

                double h = row < rowHeights.Length ? rowHeights[row] : child.DesiredSize.Height;
                child.Arrange(new Rect(col * (colWidth + ColumnSpacing), y, colWidth, h));
                i++;
            }

            return finalSize;
        }
    }
}

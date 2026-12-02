import { useState } from 'react'
import {
  Table, Database, FileText, ScrollText, LayoutDashboard, Workflow,
  KanbanSquare, CalendarDays, BarChart2, Map, Clock, BookOpen, BookOpenCheck, Code2,
  MessageSquare, Users, GitBranch, Settings, ChevronDown,
  ChevronRight, Search, Download, Zap, Bell,
} from 'lucide-react'
import { Input } from '@/components/ui/input'

interface Topic {
  title: string
  content: string[]
  tips?: string[]
  warnings?: string[]
  examples?: string[]
}

interface Section {
  id: string
  title: string
  icon: React.ElementType
  color: string
  summary: string
  topics: Topic[]
}

const sections: Section[] = [
  // ─── TABLES ────────────────────────────────────────────────────────────────
  {
    id: 'tables',
    title: 'Tables',
    icon: Table,
    color: 'text-blue-400',
    summary: 'Tables are the foundation of every Pike app. Each table is a real database table with typed columns, indexes, and relationships. All record operations — create, read, update, delete — happen through tables.',
    topics: [
      {
        title: 'Unique, Indexed & the Add Field popup',
        content: [
          'Marking a field Unique or Indexed now creates (or drops) the matching database index when you save — both on new fields and when you toggle it on an existing field.',
          'The Add Field popup keeps the essentials (name, type, required, unique, indexed). The Read-only option was removed there since new fields are editable by default (sequence fields are read-only automatically); you can still make a field read-only when editing it from the Schema tab.',
        ],
      },
      {
        title: 'Date fields show the exact calendar date',
        content: [
          'Date-only fields display the date you entered regardless of the viewer\'s timezone — they are no longer shifted to the previous day in timezones behind UTC.',
        ],
      },
      {
        title: 'Creating a Table',
        content: [
          'Navigate to Tables in the left sidebar and click "New Table".',
          'Enter a table name (required) and an optional description.',
          'The table name is used internally; the Display Name (optional) is shown in the UI.',
          'After creation, the table is immediately ready — a physical database table is provisioned automatically in the background.',
          'Every new table starts with five built-in system fields: ID (UUID primary key), Created By (user who inserted the record), Created On (insert timestamp), Updated By (user who last edited), and Updated On (last-edit timestamp).',
          'System fields are always present and cannot be deleted or renamed.',
          'You can also create tables visually in the DB Designer — both methods produce the same result.',
        ],
        tips: [
          'Give tables singular names (e.g. "Employee" not "Employees") — Pike uses the name in forms and labels automatically.',
          'Use the Description field to document what the table is for; it appears as a tooltip in the UI.',
        ],
      },
      {
        title: 'Adding & Managing Fields',
        content: [
          'Open a table and click "+ Add Field" in the column header row, or use Table Settings → Fields.',
          'Choose a field type from the type picker (see Field Types below for the full list).',
          'Set a field name — this becomes the physical column name. Names are lowercased automatically.',
          'Configure field options: Required (must have a value), Unique (no duplicates), Indexed (faster filtering/sorting).',
          'Drag fields in the field list to change their display order in the grid.',
          'To rename a field, click the field name in Table Settings and type a new name.',
          'To delete a field, open Table Settings → Fields, hover the field, and click the delete icon. This drops the physical column — the action is irreversible.',
          'Formula fields are computed at read time and cannot be written to directly.',
          'Relation fields do not store values directly; the value is stored via the linked record\'s ID in a foreign key column.',
        ],
        tips: [
          'Index fields you filter or sort on frequently — it significantly speeds up queries on large tables.',
          'Mark fields Unique at the database level to prevent duplicate entries (e.g. email addresses).',
          'Avoid special characters in field names — stick to letters, numbers, and underscores.',
        ],
        warnings: [
          'Deleting a field permanently removes it and all its data from every record in the table.',
          'Renaming a field updates metadata but does NOT rename existing data — saved SQL views referencing the old column name will break.',
        ],
      },
      {
        title: 'Field Types Reference',
        content: [
          'Text — General-purpose text up to 4,096 characters. Use for names, titles, descriptions.',
          'Rich Text — Multi-line formatted text with markdown. Rendered with bold, italic, lists, and code blocks.',
          'Number — Floating-point numeric value. Use for quantities, prices, scores, percentages.',
          'Date — Calendar date (no time). Stored as YYYY-MM-DD. Displays formatted based on locale.',
          'DateTime — Date with time. Stored as ISO 8601 timestamp. Use for events, deadlines, log entries.',
          'Boolean — True/false toggle. Rendered as a checkbox in grids and forms.',
          'Email — Text field validated as a valid email address format.',
          'URL — Text field validated as a URL. Rendered as a clickable link in the grid.',
          'Phone — Text field for phone numbers. Stored as entered; no format enforcement by default.',
          'Select — Single-choice dropdown. Its options come from a Lookup list: Edit field › Links to › Option of a lookup list.',
          'Multi-Select — Multiple choices from a Lookup list. Values are stored as comma-separated text.',
          'File — An uploaded attachment (image, SVG, or PDF). Stored embedded in the database or in Azure Blob storage; images support an annotation/markup editor. See "Attachments: files, images & SVG" below.',
          'SVG — An image whose vector annotations (pen, arrow, rectangle, text, star) are saved as editable SVG shapes, so the markings can be re-edited later. See "Attachments" below.',
          'User — References a workspace user by their ID. Renders as a user picker with avatar.',
          'Relation — Links this record to a record in another table (foreign key). Renders as a relation picker.',
          'Lookup — Pulls a value from a predefined Lookup list (static or SQL-based). See the Lookups section.',
          'Formula — A calculated expression evaluated at read time. References other fields using {field_name} syntax.',
          'UUID — Stores a universally unique identifier string. Used for internal references.',
        ],
        tips: [
          'For Select / Multi-Select, edit the options on the Lookups screen; existing values are kept.',
          'Formula expressions support arithmetic (+, -, *, /), string concatenation, and conditional logic (IF, UPPER, LOWER, LEN, etc.).',
        ],
      },
      {
        title: 'Viewing Records on the Table Page',
        content: [
          'Open a table and choose the Data tab for a read-only preview of its records — rows are records, columns are fields.',
          'Search all columns, filter by column, sort by clicking a header, and choose and reorder columns with the Columns button.',
          'Use the "Open record" icon on a row to open the record page: its fields, its linked child records as tabs, and its Activity (history and comments).',
          'To edit records, save views, import data or customize columns, use a Data Grid (Builder › Data Grids) — the editable, spreadsheet-style view of a table.',
        ],
        tips: [
          'The App Builder can create a data grid for any table: "add a grid for Work Orders".',
        ],
      },
      {
        title: 'Saved View Layouts',
        content: [
          'A saved view can show the table as Grid, Gallery, Kanban, Calendar, Timeline, Workload or My Tasks. The layout comes from the saved view (the App Builder can create one with create_saved_view); the table page has no layout toolbar of its own.',
          'Grid — Default spreadsheet-style row/column layout. Best for data entry and bulk editing.',
          'Gallery — Card-based layout, one card per record. Shows the title field and a configurable set of fields.',
          'Kanban — Board view grouped by a select/text field. Drag cards between columns to update the field.',
          'Calendar — Records plotted on a month/week/day calendar using a date field.',
          'Timeline — Gantt-style horizontal bars showing start-to-end date ranges.',
          'Workload — Grouped by an assignee field showing work distribution over time.',
          'My Tasks — Filtered to records assigned to the currently logged-in user.',
          'Each view uses the same underlying data — switching views never changes records.',
        ],
      },
      {
        title: 'Filtering Records',
        content: [
          'Global search: Type in the search bar at the top of the table to search across all text-type fields simultaneously.',
          'Column filter: Click the filter icon that appears when hovering a column header to enter a filter value for that column. The filter uses a LIKE (contains) match.',
          'Only one column filter can be active at a time; global search is ignored when a column filter is set.',
          'Active filters are shown in the toolbar. Click X on a filter chip to clear it.',
          'Filters are not saved when you leave the table unless you save them as a Saved View.',
          'Row-level security filters (set by Admins on custom roles) are applied on top of any user-set filters and cannot be overridden.',
        ],
        tips: [
          'For exact-match filtering, type the full value. For partial match, type a fragment — the filter uses "contains" matching.',
        ],
      },
      {
        title: 'Saved Views',
        content: [
          'A Saved View stores a specific combination of filters, column visibility, sort order, and column order for a table.',
          'Click "Save View" in the toolbar, give it a name, and optionally set it as the default view for this table.',
          'Saved views appear in a dropdown next to the table name. Click one to apply it instantly.',
          'Views can be edited (update the current filter/sort and re-save with the same name) or deleted.',
          'Setting a view as the default means it loads automatically whenever you open the table.',
          'Saved views are per-app, not per-user — all members see the same list of saved views.',
        ],
      },
      {
        title: 'Importing Data from Excel',
        content: [
          'Click the Upload icon in the table toolbar to open the Import Data dialog.',
          'Select an Excel (.xlsx) file from your computer. The first sheet is used by default.',
          'Map each spreadsheet column to a table field. Unmapped columns are ignored.',
          'Choose an optional Upsert Key — a field that is used to match existing records. If a record with the same key value exists, it is updated; otherwise a new record is created.',
          'Without an upsert key, all rows are inserted as new records regardless of duplicates.',
          'Click "Import" to start the import. A progress indicator shows the result: how many records were created and updated.',
          'Import errors (e.g. invalid data types) are shown per-row after the import completes.',
        ],
        tips: [
          'Prepare your Excel file with a header row matching field names exactly to make column mapping faster.',
          'For large imports (thousands of rows), the import runs in batches to avoid timeout errors.',
        ],
        warnings: [
          'There is no automatic rollback on partial failures — some rows may import successfully while others fail. Review the error report carefully.',
        ],
      },
      {
        title: 'Exporting Data to Excel',
        content: [
          'Click the Download icon in the table toolbar to export the current table view to an Excel file.',
          'The export respects the current filter and sort — only the rows matching your active filter are exported.',
          'All visible columns are included. Hidden columns are excluded.',
          'The export is limited to the current page size for very large tables; use the page size selector to increase it before exporting.',
          'The downloaded file is named after the table with a timestamp suffix.',
        ],
      },
      {
        title: 'Exporting & Importing Tables (schema + records)',
        content: [
          'Separate from the Excel record export, you can export whole tables — their schema (fields, types, flags) AND their record data — as a portable JSON bundle, then import them into any app.',
          'On the Tables page, click "Export Tables" and select which tables to include, or use an individual table\'s hover menu → "Export table (schema + records)". The selection downloads as a single .json bundle.',
          'Click "Import Tables" (requires the table "create" permission) and choose a previously exported .json bundle — the tables are recreated in this organization (every app in it can use them) and their rows are inserted.',
          'This differs from Export & Import Apps: an app export carries the whole app\'s structure but NOT record data, whereas a table export DOES include the rows.',
        ],
        tips: [
          'Use table export to copy a reference table together with its data (e.g. a Status or Region table and its rows) into another app — an app export would bring the structure but leave the table empty.',
        ],
      },
      {
        title: 'Deleting Records',
        content: [
          'Hover a row to reveal the delete icon (trash) on the left. Click it to delete that single record.',
          'Tick the checkbox at the left of multiple rows to select them, then click "Delete Selected" in the bulk action toolbar that appears.',
          'Deleted records are permanently removed — there is no recycle bin or undo.',
          'If the record is referenced by a relation field in another table with a cascade delete, related records in that table may also be deleted automatically.',
        ],
        warnings: [
          'Record deletion is irreversible. Always export your data before bulk-deleting if you are unsure.',
        ],
      },
      {
        title: 'Record Comments',
        content: [
          'Open the Record Detail Drawer and scroll to the Comments section at the bottom.',
          'Type a comment and press Enter or click Send to save it.',
          'Comments are threaded per record and include the author name and timestamp.',
          'Comments cannot currently be edited or deleted after posting.',
          'Use comments for status updates, review notes, or team communication tied to a specific record.',
        ],
      },
      {
        title: 'Attachments: files, images & SVG',
        content: [
          'Two field types hold uploads: File (any document/image — PDF, PNG, JPG, etc.) and SVG (an image with editable vector annotations).',
          'In a record, click a file/SVG cell to upload, then click the thumbnail or filename to open a full-screen preview — zoom with Ctrl/Cmd+scroll and pan by dragging. Images and PDFs preview inline; other types offer a download.',
          'Download options include the flattened image (a PNG with any markings baked in), the original/raw value, or the SVG markup.',
          'Image markup editor — click the pencil on an image or SVG to annotate it. Tools: select, pan, pen (freehand), arrow, rectangle, text, and star, in seven colors with an adjustable size (1–12). Undo with Ctrl/Cmd+Z; remove a selected shape with Delete/Backspace.',
          'On an SVG field, annotations are stored as editable SVG shapes so you can reopen and adjust them later; on a File field, markings are kept alongside the original so the image can be re-edited.',
          'Allowed types are images, SVG, and PDF.',
        ],
        tips: [
          'Use an SVG field when you want markings (callouts, redlines) to stay editable; use a File field for general document/image attachments.',
        ],
      },
      {
        title: 'Attachment storage: embedded vs Azure Blob',
        content: [
          'Each File/SVG field stores its uploads one of two ways, chosen on the field in the table editor.',
          'Embedded (default) — the file is kept inline in the database. No setup, works in any deployment, best for smaller files.',
          'Azure Blob — the file is uploaded to Azure Blob storage and the record keeps only a small reference. Best for larger files and many attachments, and it keeps the database lean. It needs an Azure Blob integration (App Settings → Integrations), or the platform-wide storage fallback.',
          'Set the mode when creating or editing the field — a "Store in Azure Blob" toggle appears when Blob storage is available. Switching modes affects only new uploads; existing values keep working and are not rewritten.',
        ],
        warnings: [
          'Uploads are capped at 50 MB on the server, and the UI applies a smaller soft limit (around 5 MB for File fields). Use Azure Blob for large files.',
        ],
      },
    ],
  },

  // ─── DB DESIGNER ──────────────────────────────────────────────────────────
  {
    id: 'designer',
    title: 'DB Designer',
    icon: Database,
    color: 'text-violet-400',
    summary: 'The DB Designer is a visual canvas for designing your entire data model. Create tables, add fields, and draw relationships between tables — all without writing SQL. Changes made here are reflected immediately in the actual database.',
    topics: [
      {
        title: 'Navigating the Canvas',
        content: [
          'Open DB Designer from the sidebar. Each table appears as a draggable node card.',
          'Pan the canvas by clicking and dragging on an empty area.',
          'Zoom in and out using the scroll wheel or the + / – buttons in the toolbar.',
          'Click "Fit View" to zoom out and centre all tables in the viewport.',
          'Use the mini-map in the bottom-right corner to quickly navigate large schemas with many tables.',
          'Rearranging nodes is purely visual — it never affects your data.',
          'Table positions, pan, and zoom are NOT saved automatically. Click "Save Layout" in the toolbar to persist the current arrangement (positions + pan/zoom). If you navigate away without saving, layout changes are lost.',
          'Click "Auto Layout" to arrange the tables into a tidy graph automatically. Auto Layout only rearranges the canvas — click "Save Layout" afterwards to keep it.',
          'The canvas supports schemas with dozens of tables; colour-code related tables by using matching icon colours in App Settings.',
        ],
      },
      {
        title: 'Creating Tables on the Canvas',
        content: [
          'Click "+ Add Table" in the top toolbar to create a new table directly from the canvas.',
          'A new node appears. Click the node header to rename the table.',
          'Click "Add Field" inside the node to add fields without leaving the canvas.',
          'Choose the field type from the inline dropdown and set the field name.',
          'Toggle Required, Unique, and Indexed flags directly inside the node.',
          'All changes are saved to the database in real time — no separate save step needed.',
        ],
        tips: [
          'Create all tables first, then draw relationships. It is easier to see the full schema before wiring it up.',
        ],
      },
      {
        title: 'Drawing Relationships',
        content: [
          'Hover over a table node to reveal the connector dots on the edges.',
          'Click and drag from a connector dot on one table to another table to draw a relationship.',
          'A relationship configuration panel opens. Choose the relationship type: One-to-Many, Many-to-One, or Many-to-Many.',
          'For One-to-Many: select which field on the "many" side holds the foreign key. A new FK column is added to the physical table automatically.',
          'For Many-to-Many: a junction table is created automatically to store the pairs. The junction table is hidden from the sidebar but accessible via SQL views.',
          'Relationship arrows are labelled with cardinality (1:N, N:1, M:N) at each end.',
          'Click an existing relationship line to view or delete it.',
          'Deleting a relationship removes the FK column from the physical table — this cannot be undone.',
        ],
        tips: [
          'Always relate tables on their primary key (ID field). The FK column is automatically created on the correct side.',
          'Many-to-Many relationships are best drawn in the Designer — creating them manually via field management is more complex.',
        ],
        warnings: [
          'Deleting a relationship that has existing FK data will delete those FK column values permanently.',
        ],
      },
      {
        title: 'Reading the Schema View',
        content: [
          'Each table node shows: table name, field list with types, and PK/FK badges.',
          'PK badge (gold) marks the primary key field (ID).',
          'FK badge (purple) marks foreign key fields created by relationships.',
          'Relationship lines show which field holds the FK and which field is referenced.',
          'Users with Viewer role see the canvas in read-only mode — they cannot add tables or draw relationships.',
        ],
      },
    ],
  },

  // ─── FORMS ────────────────────────────────────────────────────────────────
  {
    id: 'forms',
    title: 'Forms',
    icon: FileText,
    color: 'text-green-400',
    summary: 'Forms provide a user-friendly interface for creating and editing records. Build multi-step forms with conditional logic, public sharing, and custom success messages — without users ever seeing the raw data grid.',
    topics: [
      {
        title: 'Removing a related grid',
        content: [
          'Each related grid in the form layout\'s Related Grids panel has a delete control — remove the ones you do not need. This only detaches the grid from the form; the underlying table, its data, and the relationship are left untouched.',
        ],
      },
      {
        title: 'Creating a Form',
        content: [
          'Go to Forms in the sidebar and click "New Form".',
          'Choose the source table that this form will insert records into.',
          'Give the form a name and optional description.',
          'The Form Builder opens with a drag-and-drop canvas. All fields from the source table are available in the right panel.',
          'Drag fields from the field palette onto the canvas to add them to the form.',
          'Drag fields within the canvas to reorder them.',
          'Remove a field from the form by clicking the X on its card — this only removes it from the form, not from the table.',
        ],
        tips: [
          'A form does not need to include every field. Only add fields you want the user to fill in. System fields (Created On, etc.) are filled automatically.',
        ],
      },
      {
        title: 'Configuring Form Fields',
        content: [
          'Click a field card on the canvas to open its configuration panel on the right.',
          'Label — Override the display label shown to users (defaults to the field name).',
          'Required — Mark the field as mandatory. The form will not submit if this field is empty.',
          'Col Span — Set to 1 (half-width) or 2 (full-width) to control field layout on the form.',
          'Placeholder — Add hint text shown inside the input before the user types.',
          'Visibility Condition — Show or hide this field based on the value of another field.',
          'Validation Rules — Add field-specific rules such as minimum length or regex pattern.',
          'Help Text — Add a short description shown below the input to guide the user.',
        ],
      },
      {
        title: 'Lookup, Formula & Relation Fields (advanced config)',
        content: [
          'When a field on the form is a lookup, formula, or relation field, its advanced configuration appears inline on the field card automatically — there is no separate expand/collapse step.',
          'Lookup fields show the lookup source plus a column-mapping table — map the lookup\'s columns to other form fields so picking an option auto-fills them.',
          'Formula fields show an inline formula-rule picker and the field-level rules (validation / default / visibility) bound to that field.',
          'Relation fields show the related table and a column-mapping table for pulling the linked record\'s columns into other fields on the form.',
          'Each mapping row can be hidden with its eye toggle to stop it pulling a column through, without deleting it.',
        ],
      },
      {
        title: 'Conditional Visibility',
        content: [
          'Conditional visibility lets you show or hide a field based on the current value of another field on the same form.',
          'Open a field\'s config and click "Add Condition" in the Visibility section.',
          'Choose the controlling field, the operator (equals, not equals, contains, is empty, is not empty), and the trigger value.',
          'The field will only be visible when the condition is met. When hidden, its value is not submitted.',
          'You can chain multiple conditions with AND / OR logic.',
          'Common use case: show an "Other" text field only when a Select field\'s value is "Other".',
        ],
        examples: [
          'Show "Reason for Leaving" field only when "Employment Status" = "Terminated".',
          'Show "Shipping Address" only when "Delivery Method" = "Ship".',
          'Hide "Manager Name" when "Is Manager" = true.',
        ],
      },
      {
        title: 'Multi-Step Forms',
        content: [
          'Multi-step forms split fields across multiple pages that the user navigates with Next / Back buttons.',
          'Click "+ Add Step" in the form builder toolbar to add a new step.',
          'Drag fields to different steps using the step selector at the top of each field.',
          'Each step can have its own title and description shown to the user.',
          'Required field validation runs per-step — the user cannot advance to the next step until all required fields on the current step are filled.',
          'A progress indicator shows the user which step they are on.',
        ],
        tips: [
          'Group logically related fields together on the same step. Keep each step short (3–6 fields) to avoid overwhelming users.',
        ],
      },
      {
        title: 'Success & Error Configuration',
        content: [
          'Configure what happens after a successful form submission in the "Success" tab of the form builder.',
          'Success Message — A custom message shown to the user after they submit. Supports markdown formatting.',
          'Redirect URL — Optionally redirect the user to an external URL after submission.',
          'Show Record — Open the newly created record in the grid (internal users only).',
          'Allow Resubmit — Show a "Submit Another" button so users can fill the form again immediately.',
        ],
      },
      {
        title: 'Public Forms',
        content: [
          'Toggle "Public" on in the form settings to make the form accessible without login.',
          'A public form URL is generated — share this link with anyone, even users who don\'t have a Pike account.',
          'The public form URL looks like: /forms/{form_id}/entry',
          'Public forms are subject to rate limiting to prevent spam.',
          'Data submitted via public forms is stored in the same table as data from logged-in users.',
          'The "Created By" field on records submitted via public forms is set to the system user.',
        ],
        tips: [
          'Use public forms for external feedback collection, customer onboarding, survey submissions, or request intake.',
        ],
      },
      {
        title: 'Editing Records with a Form',
        content: [
          'Forms can also be used in "edit mode" to update an existing record.',
          'Open the Record Detail Drawer for any record, click "Open Form", and choose the form to use.',
          'In edit mode, fields are pre-populated with the current record values.',
          'Only fields included in the form are updated on submission — other fields are unchanged.',
          'Required validation in edit mode only applies to fields that the user actually modifies.',
        ],
      },
      {
        title: 'Embedded DataGrids (child records)',
        content: [
          'Replaces the legacy "Child Section" pattern. A form can embed a DataGrid showing records related to the parent record via a one-to-many relationship.',
          'In the Form Builder, scroll to the "Related Grids" panel — every grid whose source table has a relationship to this form\'s table is listed.',
          'Click "Attach" to embed a related grid as a tab or inline section. The embedded grid is automatically filtered to the parent record (the grid\'s FK column is auto-set when adding child rows).',
          'The user can add, edit, and delete child rows inline without leaving the form.',
          'Cell-save / row-save / batch-save semantics are inherited from the grid\'s own configuration.',
          'Validation rules and default rules attached to the child grid\'s columns or to the child table fire on each child-row save (see the Rules section).',
          'Example: an "Order" form embeds an "Order Items" grid — one form session creates the order and all its line items, each item validated independently.',
        ],
        tips: [
          'Configure the child grid separately (in the DataGrids section of the sidebar). Column overrides, save mode, and rule bindings on the grid are reused when embedded.',
        ],
      },
      {
        title: 'Visibility, Defaults, Validation — see the Rules section',
        content: [
          'Field-level conditional visibility, default values, and validation are authored as Rules in the unified Rules engine and bound to form fields with the shield icon on each field card.',
          'See the dedicated Rules section for the four rule kinds (validation, default, visibility, formula) and how to attach them to form fields or grid columns.',
        ],
      },
    ],
  },

  // ─── REPORTS ──────────────────────────────────────────────────────────────
  {
    id: 'reports',
    title: 'Reports',
    icon: ScrollText,
    color: 'text-amber-400',
    summary: 'Reports are saved, configured views of your data with filters, grouping, sorting, and aggregation. Use them as standalone data views or embed them as widgets on dashboard Pages.',
    topics: [
      {
        title: 'Creating a Report',
        content: [
          'Go to Reports in the sidebar and click "New Report".',
          'Choose a report type: Table, Summary, or Chart.',
          'Select the data source — either a table or a SQL View.',
          'Configure the report: choose columns, apply filters, set sort order and grouping.',
          'Save the report. It now appears in the Reports list and can be embedded in Pages.',
          'Reports are per-app and visible to all members with the "report: view" permission.',
        ],
      },
      {
        title: 'Table Reports',
        content: [
          'A Table Report is a grid of records, similar to the table view but with a saved, fixed configuration.',
          'Choose which columns to display and in what order.',
          'Set a default sort field and direction.',
          'Apply fixed filters that are always applied — users viewing the report cannot change them.',
          'Table reports support pagination and search within the report view.',
          'Use table reports when you want to share a pre-filtered, pre-sorted view of a table with team members.',
        ],
        examples: [
          '"Open Tickets" — shows all records where Status = "Open", sorted by Created On ascending.',
          '"My Leads" — shows contacts where Assigned To = current user.',
          '"Overdue Tasks" — shows tasks where Due Date < today and Status != "Done".',
        ],
      },
      {
        title: 'Summary Reports',
        content: [
          'Summary Reports aggregate data — counts, sums, averages, min/max — grouped by one or more fields.',
          'Choose a Group By field (e.g. Status, Category, Assigned To).',
          'Add aggregate columns: Count (records in group), Sum (numeric field total), Avg, Min, Max.',
          'Summary reports can have multiple group-by levels for nested aggregations.',
          'The output is a compact table showing one row per unique group value.',
          'Summary reports are ideal for dashboards — e.g. "Total sales by region" or "Task count by status".',
        ],
        examples: [
          'Count of tickets grouped by Status: Open=12, In Progress=5, Closed=48.',
          'Sum of deal value grouped by Sales Rep.',
          'Average hours logged grouped by project and week.',
        ],
      },
      {
        title: 'Chart Reports',
        content: [
          'Chart Reports visualise data as bar, horizontal bar, line, area, pie, donut, radar, funnel or gauge charts.',
          'Select chart type, X-axis field (categories), and Y-axis field (values or aggregate).',
          'Apply filters to narrow the data plotted.',
          'Group By lets you produce multi-series charts (e.g. sales per month per region).',
          'Charts are interactive — hover over bars or points to see exact values.',
          'Chart Reports can be added as widgets on Pages (Dashboard pages).',
        ],
      },
    ],
  },

  // ─── PAGES ────────────────────────────────────────────────────────────────
  {
    id: 'sections',
    title: 'Sections',
    icon: LayoutDashboard,
    color: 'text-pink-400',
    summary: 'Sections are custom, reusable blocks built with AI that you can embed on any page.',
    topics: [
      {
        title: 'Building a Section',
        content: [
          'Ask the App Builder panel (the AI on the right of every app screen, Ctrl+I) to build a section from a natural-language prompt, then embed it on any page.',
          'The Sections area lists them and opens the HTML/CSS/JS editor with a live preview, for hand-editing and checkpoints.',
        ],
      },
    ],
  },
  {
    id: 'pages',
    title: 'Pages (Dashboards)',
    icon: LayoutDashboard,
    color: 'text-cyan-400',
    summary: 'Pages are drag-and-drop dashboards that combine multiple reports, charts, KPIs, and text blocks into a single view. Pages can be set as an app\'s home screen and shared with all members. A page can also be a Custom Page — a full HTML/CSS/JavaScript page you author or generate with AI (see below).',
    topics: [
      {
        title: 'Custom (AI-built) pages',
        content: [
          'Ask the App Builder panel (the AI on the right of every app screen, Ctrl+I) to build a standalone page from a natural-language prompt. You can attach images or mockups for it to use as visual context.',
          'Opening a custom page from Pages gives you the HTML/CSS/JS editors with a live preview, so you can hand-edit what was generated and keep checkpoints.',
        ],
      },
      {
        title: 'Creating a Page',
        content: [
          'Go to Pages in the sidebar and click "New Page".',
          'Give the page a name and optional description.',
          'Choose Standard (built from widgets) or Custom (AI) (a full page written in HTML, CSS and JavaScript with AI help).',
          'In the Page Builder, click "Add row" and choose 1–4 columns (two- and three-cell rows also have unequal presets such as ⅔ · ⅓).',
          'Pick a widget in the library on the left, then click an empty cell to place it. Select a placed widget to configure it.',
          'Use "Add Tab" for page tabs; drag tabs to reorder and double-click to rename.',
          'Set the page icon, "In nav" / "Hidden" and an optional refresh interval in the header, then click Save.',
        ],
      },
      {
        title: 'Widget Types',
        content: [
          'Your content — one entry per Form, Report, Data Grid, Kanban, Chart, Schedule, Map, Timesheet and Section you have built.',
          'Record Count (KPI) — one number: a count, or the Sum / Average / Min / Max of a field, optionally filtered and compared with the previous period.',
          'Metric Strip and Goal Progress — several KPI tiles in a row, or progress bars against targets.',
          'Record List and Activity Feed — the latest or next few records; rows can open a record page.',
          'Filter Bar — filter controls that narrow every widget on the page that reads the same table.',
          'Link / Button — go to another page, go back, or open a URL. Run workflow — a button that starts a workflow.',
          'Text / Heading, Rich Text (Markdown-style), Image, Divider and Spacer — layout and explanation.',
          'Tabs — a strip of panels, each with its own widgets.',
          'Agent — a chat with one of the app\'s AI agents.',
        ],
      },
      {
        title: 'KPI Widgets in Detail',
        content: [
          'Select a source table or saved SQL view, then Count, or Sum / Average / Min / Max of a numeric field.',
          'Add filters to count a slice (for example status is not Completed).',
          'The widget title is the label under the number. Choose a size, a format (number, compact, currency, percent) and an optional trend against the previous week, month, quarter or year.',
          'KPI tiles read fresh data when the page loads and on the page or widget refresh interval.',
          'Multiple KPI widgets can be placed in a row for a metrics bar at the top of a page.',
        ],
        examples: [
          'Count of all records where Status = "Active".',
          'Sum of "Amount" field across all deal records.',
          'Average of "Resolution Time" for closed tickets.',
        ],
      },
      {
        title: 'Setting a Page as the App Home Screen',
        content: [
          'Go to App Settings → General.',
          'Under "Home Page", choose the page you want members to see when they first open the app.',
          'If no home page is set, the default App Overview screen is shown.',
          'The home page setting applies to all members — it cannot be personalised per user.',
        ],
      },
      {
        title: 'Page Permissions',
        content: [
          'Pages are visible to members with the "dashboard: view" permission.',
          'Admin and Contributor roles can view pages by default.',
          'Custom roles can have the dashboard view permission toggled on or off.',
          'Page editing (adding / removing widgets) requires the "dashboard: edit" permission, which only Admins have by default.',
        ],
      },
      {
        title: 'Custom Pages (HTML / CSS / JavaScript)',
        content: [
          'A page can be one of two kinds: a standard dashboard (the drag-and-drop widgets covered above) or a Custom Page — a full HTML / CSS / JavaScript page you write or generate with AI.',
          'Create one in Pages → "New Page", switching the kind from "standard" to "custom". Custom pages open in a code builder instead of the widget canvas.',
          'The builder has three tabbed code editors (HTML, CSS, JavaScript) with syntax highlighting, plus an AI prompt that generates or refines the page from a plain-English description. The AI is schema-aware (it knows your tables and fields), and generated content streams into the editors live with a preview alongside.',
          'At runtime the page renders inside a sandboxed iframe: its scripts run but cannot read your login token, cookies, or call the API directly. Instead it talks to the app through an injected "Pike" SDK — list tables, query records, create/update/delete records, get the current user, resolve file URLs, and read theme colors.',
          'All data operations performed by a custom page run as the logged-in user and respect that user\'s permissions — a custom page cannot escalate access.',
          'The page automatically receives the app\'s theme colors as CSS variables and restyles when the theme changes.',
          'Custom pages are part of the app: drafts publish to a snapshot and are included in app export and version history, exactly like standard pages. Total HTML + CSS + JS is capped at 256 KB.',
        ],
        tips: [
          'Reach for a custom page when widgets aren\'t enough — a bespoke landing page, a specialized form, or a custom visualization. Let the AI draft it from a description, then refine the code by hand.',
        ],
      },
    ],
  },

  // ─── WORKFLOWS ────────────────────────────────────────────────────────────
  {
    id: 'workflows',
    title: 'Workflows',
    icon: Workflow,
    color: 'text-orange-400',
    summary: 'Workflows automate actions in response to data changes or on a time-based schedule. Build multi-step pipelines with conditional branching, loops, and a wide range of actions — without writing code.',
    topics: [
      {
        title: 'Understanding Workflows',
        content: [
          'A Workflow has two parts: a Trigger (what starts it) and a series of Steps (what it does).',
          'Workflows run automatically when the trigger conditions are met.',
          'Workflows can be enabled or disabled with a single toggle — disabled workflows never fire.',
          'Each workflow is linked to one app and runs within that app\'s data context.',
          'All workflow runs are logged and visible in the Workflow Runs page.',
        ],
      },
      {
        title: 'Trigger Types',
        content: [
          'Record Created — Fires when a new record is inserted into the selected table.',
          'Record Updated — Fires when an existing record in the selected table is changed. Optionally filter to specific fields or values.',
          'Record Deleted — Fires when a record is deleted from the table.',
          'Scheduled (Cron) — Fires on a time schedule defined by a cron expression. Runs independently of record changes.',
          'Manual — Runs on demand: from the builder, a page "Run workflow" button, a custom page (Pike.runWorkflow), the App Builder or the API.',
          'A workflow can have several triggers (Triggers page). Each can skip or restart overlapping runs, depend on another workflow\'s last run, set a timeout and pass an initial context.',
        ],
        tips: [
          'For "Record Updated", set Watch fields so the trigger fires only when those columns change.',
          'Schedules run in UTC.',
        ],
      },
      {
        title: 'Action Step Types',
        content: [
          'Flow control — If / Else (branches checked in order, the last is else), Switch (by one field\'s value), Loop (each item of a list), Parallel (branches at once) and End.',
          'Send Email — via the app\'s SendGrid integration; skipped with a warning when none is configured.',
          'Notification — an in-app notification to all members, one user, or the user in a record field.',
          'Run Python — your code with record, context, query_table() and get_record(); can run on a runtime.',
          'Create / Update / Delete Record — in any table of the organization.',
          'Call Webhook and REST API — HTTP calls with headers, a body, authentication from secrets and values extracted from the response.',
          'Approval — pauses the run until the approver selects Approve or Reject.',
          'AI Agent — runs a saved agent (with its own model) or a prompt; the answer is stored in the context.',
          'Run Tool — runs one of the app\'s tools.',
          'Generate Document — fills a .docx template and can attach it to an email.',
        ],
      },
      {
        title: 'Building a Workflow',
        content: [
          'Go to Workflows → New Workflow, name it and open it.',
          'Drag nodes from the Nodes palette onto the canvas and connect them; select a node to configure it in the Node config panel.',
          'Add one or more triggers on the Triggers page (Record Created / Updated / Deleted, Scheduled, Manual).',
          'Values from the record and earlier steps are written as {{record.field}} and {{context.name}}; secrets as {{secret:NAME}}.',
          'Toggle "Active" to enable the workflow. Toggle it off to disable without deleting.',
        ],
        tips: [
          'Use Test in the builder header to run the workflow against a sample record, then read the step trace in Workflow Runs.',
        ],
      },
      {
        title: 'Email Action Templates',
        content: [
          'Email subjects and bodies support {{record.field}} placeholders (or the short form {{field}}) that are replaced with the record\'s values at send time.',
          'Example subject: "New ticket {{record.ticket_no}} — {{record.title}}".',
          'The recipient can be a fixed address or a token such as {{record.owner_email}}.',
          'File columns can be attached, and documents produced by a Generate Document step can be attached too.',
        ],
      },
      {
        title: 'Scheduled Workflows (Cron)',
        content: [
          'Cron format (5 fields): minute  hour  day-of-month  month  day-of-week',
          '"0 9 * * 1" — Every Monday at 9:00 AM.',
          '"0 0 1 * *" — First day of every month at midnight.',
          '"*/15 * * * *" — Every 15 minutes.',
          '"0 8-17 * * 1-5" — Every hour from 8 AM to 5 PM on weekdays.',
          'Scheduled workflows can optionally query a table and loop over matching records.',
          'Cron times are in UTC. Adjust for your timezone accordingly.',
        ],
        tips: [
          'Use a cron expression validator (e.g. crontab.guru) to verify your expression before saving.',
        ],
      },
      {
        title: 'Workflow Runs & Debugging',
        content: [
          'Go to Workflow Runs in the sidebar to see the execution history.',
          'Each run entry shows: workflow name, trigger type, triggered record (if any), status (success / failed), and timestamp.',
          'Click a run to expand it and see the step-by-step execution log with input/output for each step.',
          'Failed steps show the error message and the step that caused the failure.',
          'A workflow that fails at one step does not automatically roll back earlier steps that succeeded.',
          'Runs are retained for 90 days by default.',
        ],
        warnings: [
          'Workflows imported from another app are created in the Disabled state. Always review and enable them manually.',
        ],
      },
    ],
  },

  // ─── KANBANS ─────────────────────────────────────────────────────────────
  {
    id: 'kanbans',
    title: 'Kanbans',
    icon: KanbanSquare,
    color: 'text-pink-400',
    summary: 'Kanban boards display records as cards grouped into columns by a status or category field. Drag cards between columns to update their status without opening each record individually.',
    topics: [
      {
        title: 'Creating a Kanban',
        content: [
          'Go to Kanbans in the sidebar and click "New Kanban".',
          'Choose the source table.',
          'Select the "Group By" field — this determines the columns. It should be a Select, Multi-Select, or text field.',
          'Each unique value in the group-by field becomes a column (swimlane).',
          'Choose a "Title Field" — the field shown as the card heading.',
          'Optionally choose additional fields to display on each card (e.g. due date, assignee).',
          'Save the Kanban configuration.',
        ],
      },
      {
        title: 'Using the Kanban Board',
        content: [
          'Records appear as cards in their respective column based on the group-by field value.',
          'Drag a card from one column to another to update the group-by field on that record.',
          'Click a card to open the Record Detail Drawer and edit all fields.',
          'Click "+ New Card" at the bottom of any column to create a new record with that column\'s status pre-filled.',
          'The card count per column is shown in the column header.',
          'Columns without any cards are still shown so you can drag cards into them.',
          'Search and filter controls at the top apply across all columns simultaneously.',
        ],
        tips: [
          'For a task management board, use a "Status" Select field with values like: Backlog, In Progress, Review, Done.',
          'For a CRM pipeline, use a "Stage" Select field with values like: Lead, Qualified, Proposal, Won, Lost.',
        ],
      },
    ],
  },

  // ─── CHARTS ──────────────────────────────────────────────────────────────
  {
    id: 'charts',
    title: 'Charts',
    icon: BarChart2,
    color: 'text-emerald-400',
    summary: 'Build standalone charts from any table or SQL view. Charts can be embedded as widgets on Pages or used as standalone visualisations.',
    topics: [
      {
        title: 'Creating a Chart',
        content: [
          'Go to Charts in the sidebar and click "New Chart".',
          'Choose a chart type: Bar, Horizontal Bar, Line, Area, Pie, Donut, Radar, Funnel or Gauge.',
          'Select the data source — a table or SQL View.',
          'Configure the X-axis: choose a field (typically a category or date).',
          'Configure the Y-axis: choose a numeric field and an aggregate function (Sum, Count, Avg, Min, Max).',
          'Optionally add a Group By field to create multi-series charts.',
          'Set Max items and Sort, and a Target for gauges. Style: palette, stacked, smooth curves, legend, grid, value labels and value format.',
          'The Live Preview updates as you change settings; click Save.',
        ],
      },
      {
        title: 'Chart Types',
        content: [
          'Bar Chart — Compares values across categories. Best for comparing totals across groups.',
          'Line Chart — Shows trends over time. Best for date-based X-axis with a numeric Y-axis.',
          'Pie Chart — Shows proportional distribution. Best when there are 5 or fewer categories.',
          'Area Chart — Like a line chart but with the area under the line filled. Emphasises volume.',
          'Donut, Radar, Funnel and Gauge — a pie with a hole; values across several axes; stages with the drop-off between them; one number against a target.',
        ],
        tips: [
          'For time-series charts, use a Date or DateTime field on the X-axis and set grouping to "by month" or "by week".',
          'Pie charts become hard to read with more than 6–8 slices. Use Bar instead for many categories.',
        ],
      },
      {
        title: 'Multi-Series Charts',
        content: [
          'Add a Group By field to split data into multiple series (lines, bar groups).',
          'Example: Sales by Month grouped by Region produces one line per region on a line chart.',
          'Each series gets a distinct colour automatically.',
          'The chart legend is interactive — click a series name to show/hide it.',
        ],
      },
    ],
  },

  // ─── SCHEDULES ────────────────────────────────────────────────────────────
  {
    id: 'schedules',
    title: 'Schedules',
    icon: CalendarDays,
    color: 'text-teal-400',
    summary: 'Schedules display records on a calendar using one or two date fields as the event start and end. Switch between month, week, and day views. Click dates to create records directly from the calendar.',
    topics: [
      {
        title: 'Setting Up a Schedule',
        content: [
          'Go to Schedules in the sidebar and click "New Schedule".',
          'Choose the source table.',
          'Select the Start Date field — records are plotted using this field as the event start.',
          'Optionally select an End Date field — if set, events span multiple days.',
          'Choose a Title Field — the field shown as the event label on the calendar.',
          'Optionally select a Color Field — a Select field whose values map to event colours.',
          'Save the schedule.',
        ],
      },
      {
        title: 'Using the Calendar',
        content: [
          'Switch between Month, Week, and Day views using the toolbar buttons.',
          'Navigate between periods with the < > arrow buttons or click "Today" to return to the current date.',
          'Events are shown as coloured bars on the relevant dates.',
          'Click an event to open the Record Detail Drawer.',
          'Click an empty date cell (in month view) or time slot (in week/day view) to create a new record with that date pre-filled.',
          'Drag an event to a different date to update the start date field on the record.',
          'Events that span multiple days are shown as long bars across the relevant range.',
        ],
      },
    ],
  },

  // ─── MAPS ────────────────────────────────────────────────────────────────
  {
    id: 'maps',
    title: 'Maps',
    icon: Map,
    color: 'text-lime-400',
    summary: 'Maps plot records as pins on an interactive map using address or coordinate fields. Useful for visualising customer locations, site visits, delivery routes, and any geo-tagged data.',
    topics: [
      {
        title: 'Setting Up a Map',
        content: [
          'Go to Maps in the sidebar and click "New Map".',
          'Choose the source table.',
          'Select the Address field (text) or Latitude/Longitude fields (two number fields).',
          'Choose a Title Field for the popup label when clicking a pin.',
          'Optionally choose additional fields to show in the pin popup.',
          'Save the map.',
        ],
      },
      {
        title: 'Using the Map View',
        content: [
          'Records with valid address or coordinate data appear as pins on the map.',
          'Click a pin to open a popup with the record\'s configured fields.',
          'Click "Open Record" in the popup to open the full Record Detail Drawer.',
          'Use the search and filter controls to narrow which records are plotted.',
          'Zoom in/out with the scroll wheel or the map controls.',
          'Records without address/coordinate data are silently excluded from the map.',
        ],
        tips: [
          'For address-based maps, the address field should contain full addresses (street, city, country) for accurate geocoding.',
          'For precise control, use separate Latitude and Longitude number fields.',
        ],
      },
    ],
  },

  // ─── TIMESHEETS ───────────────────────────────────────────────────────────
  {
    id: 'timesheets',
    title: 'Timesheets',
    icon: Clock,
    color: 'text-indigo-400',
    summary: 'Timesheets provide a weekly grid for logging hours against tasks or projects. Hours are stored as records in the linked table.',
    topics: [
      {
        title: 'Creating a Timesheet',
        content: [
          'Go to Timesheets in the sidebar and click "New Timesheet".',
          'Choose the source table (the table where time entries are stored).',
          'Select the Task / Item name field — shown as the row label.',
          'Select the Date field — used to place hours in the correct column.',
          'Select the Hours field — a number field where the logged hours are stored.',
          'Save the timesheet configuration.',
        ],
      },
      {
        title: 'Logging Hours',
        content: [
          'The timesheet shows one row per task/project and one column per day of the current week.',
          'Click a cell at the intersection of a task and a day to enter the hours for that day.',
          'Press Tab to move to the next cell; Enter confirms and moves down.',
          'Daily and weekly totals are shown automatically.',
          'Navigate to a different week using the < > arrow buttons in the toolbar.',
          'Click "+ Add Row" to add a new task/project to the timesheet.',
          'Existing rows come from records already in the source table.',
        ],
      },
    ],
  },

  // ─── LOOKUPS ─────────────────────────────────────────────────────────────
  {
    id: 'lookups',
    title: 'Lookups',
    icon: BookOpen,
    color: 'text-rose-400',
    summary: 'Lookups define reusable lists of options that can be referenced by Lookup-type fields across any table in the app. Use static lists for fixed options or SQL queries for dynamic, data-driven lists.',
    topics: [
      {
        title: 'SQL lookups: value & label columns',
        content: [
          'SQL (dynamic) lookups no longer ask you to name Value and Label columns. The query\'s first column is used as the stored value and the second as the displayed label — order your SELECT accordingly. Static lookups still have explicit value and label columns.',
        ],
      },
      {
        title: 'Creating a Lookup',
        content: [
          'Go to Lookups in the sidebar and click "New Lookup".',
          'Give the lookup a name and optional description.',
          'Choose the lookup type: Static or Dynamic (SQL).',
          'For Static: add rows with a Value (stored in the record) and a Label (shown in the UI). The list order determines the display order.',
          'For Dynamic: write a SQL SELECT query that returns two columns: the value column and the label column. Specify which column maps to which.',
          'Save the lookup. It is now available as a data source for Lookup-type fields.',
        ],
        tips: [
          'Static lookups are ideal for small, infrequently changing lists: countries, departments, status codes.',
          'Dynamic lookups are ideal for lists that come from other tables: e.g. a list of all active projects.',
        ],
      },
      {
        title: 'Using a Lookup in a Field',
        content: [
          'In the field editor, create a field with type "Lookup".',
          'Choose the lookup source from the dropdown — all app lookups are listed.',
          'The field stores the selected Value and displays the corresponding Label.',
          'In forms and grids, a Lookup field renders as a dropdown populated from the lookup list.',
        ],
      },
      {
        title: 'Dynamic SQL Lookups',
        content: [
          'The SQL query runs each time a form or record editor loads — results are always fresh.',
          'Reference physical table names (tbl_xxx format) in the query. Find these in the DB Designer or Table Settings.',
          'Example: SELECT id AS value, name AS label FROM tbl_abc123_def WHERE is_active = true ORDER BY name',
          'Add WHERE clauses to filter the list (e.g. only active items, only items owned by the current org).',
          'Keep queries fast — avoid complex JOINs on large tables as they run on every field render.',
        ],
        examples: [
          'SELECT id AS value, CONCAT(first_name, " ", last_name) AS label FROM tbl_employees WHERE status = "active"',
          'SELECT code AS value, description AS label FROM tbl_cost_centres ORDER BY code',
        ],
      },
      {
        title: 'Multi-column lookups & column mapping',
        content: [
          'A lookup can return more than a value and label. A static lookup\'s extra fields, or the extra SELECT columns (aliases) of a dynamic SQL lookup, are all available as columns on each option.',
          'In the option picker, each option shows all of its columns (the label plus every extra column) as chips, so a long ID or code doesn\'t hide the rest. Search matches across all columns.',
          'When a column mapping is configured on a grid or form field, the picker narrows to show only the mapped columns — keeping the dropdown focused on what you actually use.',
          'Map those extra columns to grid columns or form fields (see DataGrids → "Pulling in related data" and Forms → "Lookup, Formula & Relation Fields") so selecting one option auto-fills several fields at once.',
        ],
      },
    ],
  },

  // ─── SQL VIEWS ───────────────────────────────────────────────────────────
  {
    id: 'views',
    title: 'SQL Views',
    icon: Code2,
    color: 'text-slate-400',
    summary: 'SQL Views are saved SELECT queries that act as virtual read-only tables. Use them as data sources for Reports when you need complex joins, aggregations, or cross-table calculations.',
    topics: [
      {
        title: 'Use a View in a rule or as a formula',
        content: [
          'A saved SQL View can back a Rule: in the Rule editor, pick a View from the dropdown instead of writing SQL, and use Preview to run it inline.',
          'Used as a formula on a DataGrid column or Form field, the View runs once per record — bind the row\'s values with :id / :<column> placeholders, and the View\'s first column becomes the computed value (it should return exactly one column).',
        ],
      },
      {
        title: 'Creating a SQL View',
        content: [
          'Go to Views in the sidebar and click "New View".',
          'Give the view a name.',
          'Write a SQL SELECT statement in the editor.',
          'Reference physical table names in the format tbl_{table_id_with_underscores}. Find physical names in the DB Designer (hover over a table node) or in Table Settings.',
          'Click "Validate" to check the SQL for syntax errors before saving.',
          'Save the view. It is now available as a Report data source.',
        ],
        tips: [
          'Views are read-only — they cannot be used to insert or update data.',
          'Views run the SQL query every time a report using them is loaded. Index the underlying tables appropriately.',
        ],
      },
      {
        title: 'Common SQL View Patterns',
        content: [
          'JOIN two tables: SELECT a.name, b.amount FROM tbl_projects a JOIN tbl_invoices b ON b.project_id = a.id',
          'Aggregate with GROUP BY: SELECT status, COUNT(*) as total FROM tbl_tickets GROUP BY status',
          'Filter with WHERE: SELECT * FROM tbl_orders WHERE created_on >= NOW() - INTERVAL \'30 days\'',
          'Compute derived columns: SELECT *, (quantity * unit_price) AS line_total FROM tbl_order_items',
          'UNION two tables: SELECT name, \'Customer\' as type FROM tbl_customers UNION ALL SELECT name, \'Supplier\' as type FROM tbl_suppliers',
        ],
      },
    ],
  },

  // ─── AI BUILDER ──────────────────────────────────────────────────────────
  {
    id: 'ai-builder',
    title: 'AI App Builder',
    icon: Zap,
    color: 'text-yellow-400',
    summary: 'The AI App Builder scaffolds an entire app from a plain-English description. It generates tables, fields, relationships, forms, reports, charts, pages, workflows, and sample data in one step — giving you a working app in seconds.',
    topics: [
      {
        title: 'Using the AI Builder',
        content: [
          'Open any app — the App Builder is the panel on the right of every screen in that app. Open it with the Sparkles button on the right edge, with Ctrl+I (Cmd+I on a Mac), or from the App Builder card on the app home screen.',
          'The conversation belongs to the app, not to you: everyone who can build the app sees the same transcript, each turn labelled with who asked for it. Only an app admin can clear it.',
          'Type a description of the app you want to build in the text box. Be as specific as you like.',
          'Click "Build" or press Ctrl+Enter to start the generation.',
          'The AI generates a full build plan, then creates all the components. A progress indicator shows what is being built.',
          'When complete, a result summary lists every item created (tables, forms, reports, workflows, etc.) with success or error status.',
          'You can run the builder multiple times on the same app to add more components or extend the schema.',
          'Existing tables and fields are never deleted by the builder — it only adds new components.',
        ],
        tips: [
          'The more detail you provide, the better the schema output. Mention specific fields, statuses, and relationships.',
          'Start with the AI Builder to get 80% of the work done, then refine manually using the table editor and form builder.',
        ],
      },
      {
        title: 'Writing Effective Prompts',
        content: [
          'Name the tables explicitly: "I need a Contacts table, a Deals table, and an Activities table."',
          'Describe key fields: "Contacts should have: name, email, phone, company, status (Lead/Prospect/Customer)."',
          'Describe relationships: "Each Deal belongs to one Contact. Activities are linked to both Contacts and Deals."',
          'Describe workflows: "When a Deal status changes to Won, send an email to the assigned sales rep."',
          'Describe reports: "I need a summary report showing deal value by stage and a pipeline chart."',
          'Describe the use case: "This is a customer support system. Tickets have priority levels and SLA deadlines."',
        ],
        examples: [
          '"CRM with contacts, companies, deals pipeline (Lead/Proposal/Won/Lost) and email activity log"',
          '"Project management with projects, tasks, milestones, team assignments and time tracking"',
          '"HR system with employees, departments, job titles, leave requests (pending/approved/rejected) and performance reviews"',
          '"Inventory with products, suppliers, purchase orders, stock levels and low-stock alerts"',
          '"Help desk with tickets (priority: low/med/high/critical), categories, SLA tracking, agent assignments and escalation rules"',
        ],
      },
      {
        title: 'Attaching Reference Files',
        content: [
          'Click "Attach reference" to upload a file that the AI uses to inform the schema.',
          'Supported types: PDF documents, PNG/JPG images, CSV files, Excel (.xlsx) spreadsheets.',
          'For CSV/Excel: the AI reads the column headers and a sample of the data to infer field names and types. A preview badge shows the row and column count.',
          'For PDFs and images: the AI extracts text and visual content and uses it as schema context.',
          'Multiple files can be attached in a single build request.',
          'Attaching an existing spreadsheet is the fastest way to replicate its structure as a Pike app.',
        ],
        tips: [
          'Clean up your spreadsheet before attaching — remove merged cells, notes rows, and empty columns so the AI reads it accurately.',
        ],
      },
      {
        title: 'What Gets Generated',
        content: [
          'Tables — with typed fields (text, number, date, select, user, etc.), required flags, and foreign key relationships between tables.',
          'Forms — at least one form per table for creating records.',
          'Table Reports — a default report for each table showing all records.',
          'Summary Reports — aggregated reports where aggregations make sense (e.g. count by status).',
          'Chart Reports — bar or pie charts for numeric/category fields.',
          'Pages (Dashboards) — a home dashboard combining key reports and KPI widgets.',
          'Kanbans — for tables with a status or stage select field.',
          'Schedules — for tables with date fields (tasks, events).',
          'Workflows — basic automations like send-email-on-status-change or scheduled reminders.',
          'Sample Data — a handful of realistic example records per table so the app feels populated.',
        ],
      },
      {
        title: 'Conversation History',
        content: [
          'The App Builder conversation is shared by everyone who builds the app. Open past conversations with Conversation history, or start a New chat.',
          'Each message shows the tool calls the builder made, so you can see exactly what it created or changed.',
          'Only an app admin can clear the conversation.',
        ],
      },
      {
        title: 'Plan or Auto, and the Continue card',
        content: [
          'The composer has two modes. Auto (the default) carries out your request straight away. Plan first replies with a numbered plan and changes nothing — approve it to build exactly that, or click Edit plan to amend the wording and re-run it.',
          'A plan is part of the conversation — it is saved, marked as a proposal, and nothing in the app changes until you approve it. Because it is saved, you can reply to it ("drop the reports page", "make it simpler") and the builder answers with a revised plan.',
          'Big requests can run out of room inside a single turn. When that happens the builder does not fail — it stops, tells you what it finished and what is still outstanding, and saves the work it did. Click Continue and it picks up from there without redoing anything.',
          'The done/pending summary is written into the conversation, so it is still there after a reload and the next turn can read it.',
          'A live token counter under the chat input shows how many tokens the current reply has used. It is a progress indicator only — there is no cap to manage and running long is never an error.',
        ],
        tips: [
          'Use Plan first for anything large or destructive — it is the cheapest way to check the builder understood you before it starts creating tables.',
          'The number climbing during generation is an estimate from the streamed text; the value shown once the reply finishes is the exact count.',
        ],
      },
      {
        title: 'What the Builder Can Build & Manage',
        content: [
          'Beyond the initial scaffold, the App Builder can modify and manage almost every part of an app through chat — describe the change in plain English and it calls the matching tool.',
          'Data grids — create and update data grids, and attach a grid to a form as an embedded child grid.',
          'Rules — create validation, default, visibility, and formula rules, and bind or unbind them to fields and grid columns.',
          'Forms & fields — add, update, and remove form fields; delete forms.',
          'Records — query existing records to inspect data before making changes.',
          'Roles & permissions — create custom roles, set field-level permissions, and set row-level security filters.',
          'Reports & dashboards — delete reports and dashboards, and update dashboard layouts.',
          'Workflows — enable, disable, and delete workflows; add, update, delete, and test workflow steps; edit a step\'s Python code; inspect a workflow and review its run history.',
          'Publishing & versions — publish the app, list its versions, and revert to a previous version.',
        ],
        tips: [
          'Be specific about the target — name the form, grid, workflow, or field you want changed so the builder operates on the right component.',
        ],
      },
      {
        title: 'Copying, Editing & Resending Chat Messages',
        content: [
          'Hover over one of your own messages in the chat to reveal quick actions.',
          'Copy — click the copy icon to copy that message\'s text to the clipboard (attachment labels are left out).',
          'Edit & resend — click the pencil icon to load that message back into the composer. Change the wording and click Run / Send to resubmit it.',
          'Editing and resending replays the conversation from that point: every message after the one you edited is dropped, so the agent answers your revised message with a clean history rather than appending to the old thread.',
          'These actions are available in the App Builder chat and in any agent you build or test on the Agent Builder page.',
        ],
      },
    ],
  },

  // ─── AI CHAT ─────────────────────────────────────────────────────────────
  {
    id: 'ai-chat',
    title: 'AI Chat',
    icon: MessageSquare,
    color: 'text-purple-400',
    summary: 'AI Chat is a conversational assistant that understands your app\'s schema and can query, summarise, and explain your data in plain English. It also supports write operations (insert, update, delete) with a preview-and-confirm step.',
    topics: [
      {
        title: 'History, token counter, copy & edit',
        content: [
          'Past conversations are saved as sessions: reopen one from the History dropdown, or start a fresh one with New chat.',
          'A live token counter shows how much the current reply has used so far — it is a progress indicator, not a limit you have to manage.',
          'Hover any message to Copy it; Edit reloads a previous prompt into the composer to resend; Stop cancels a reply that is still generating.',
        ],
      },
      {
        title: 'Querying Data',
        content: [
          'Open AI Chat from the sidebar.',
          'Type a question about your data in plain English and press Enter.',
          'The AI generates and runs a SQL query against your tables, then returns the result as a formatted table or chart.',
          'The generated SQL is shown below the answer so you can review it.',
          'Results are shown inline — click "View Full Table" to open the data in a paginated grid.',
          'The AI remembers the context of the conversation — you can ask follow-up questions like "Now filter to just this month" without repeating the full context.',
        ],
        examples: [
          '"How many open tickets are there?"',
          '"Show me all deals closed this month, sorted by value descending."',
          '"What is the average resolution time for high-priority tickets?"',
          '"List the top 5 sales reps by total deal value."',
          '"Which projects have tasks overdue by more than 7 days?"',
        ],
      },
      {
        title: 'Chart Results',
        content: [
          'When the AI detects that data is best shown as a chart, it automatically renders one.',
          'Chart type is chosen by the AI (bar, line, pie) based on the data shape.',
          'You can override the chart type by asking: "Show this as a line chart" or "Make it a pie chart."',
          'Charts are interactive — hover over bars/points to see exact values.',
        ],
      },
      {
        title: 'Write Operations (Insert, Update, Delete)',
        content: [
          'You can ask the AI to modify data: "Create a new contact named John Smith with email john@example.com."',
          'The AI generates a write operation and shows a preview of what will be changed before executing.',
          'Review the preview carefully — it shows exactly which records and fields will be affected.',
          'Click "Execute" to confirm, or "Cancel" to discard.',
          'For delete operations, the AI always shows the exact records that will be deleted and requires explicit confirmation.',
          'All write operations are logged in the audit trail.',
        ],
        warnings: [
          'Write operations cannot be automatically undone. Always review the preview before confirming.',
        ],
      },
      {
        title: 'Attaching Files in Chat',
        content: [
          'Click the attachment icon to upload a file alongside your message.',
          'CSV and Excel files are read and the AI can answer questions about their content.',
          'PDFs and images are read for text content.',
          'Attaching a file does not import the data into the app — it is used only as context for the AI\'s answer.',
          'To import data from a file, use the table Import feature instead.',
        ],
      },
      {
        title: 'Chat History',
        content: [
          'Your chat history is saved per app and per user.',
          'Previous conversations appear in the left panel. Click one to resume it.',
          'Each conversation retains its full context — the AI remembers what was discussed.',
          'Start a new conversation with the "+ New Chat" button.',
        ],
        tips: [
          'For complex multi-step analyses, keep one long conversation going rather than starting new ones. The AI\'s answers improve as it accumulates context.',
        ],
      },
    ],
  },

  // ─── KNOWLEDGE BASES ───────────────────────────────────────────────────────
  {
    id: 'knowledge-bases',
    title: 'Knowledge Bases',
    icon: BookOpenCheck,
    color: 'text-sky-400',
    summary: 'A Knowledge Base is a curated collection of reference documents (policies, FAQs, product docs) that an agent can search to ground its answers — Retrieval-Augmented Generation (RAG). Paste text or upload files; Pike chunks and embeds them so agents retrieve the most relevant passages and cite the source instead of guessing. Knowledge bases are scoped to a single app.',
    topics: [
      {
        title: 'What a Knowledge Base Is',
        content: [
          'A knowledge base (KB) is an app-scoped store of documents that have been split into chunks and turned into vector embeddings for semantic search.',
          'When an agent answers a question, the Search Knowledge Base tool finds the passages most similar in meaning to the question and returns them, with the source document title, so the agent can quote and cite real content.',
          'This grounds answers in your own documents — support FAQs, HR policies, product manuals — rather than the model\'s general knowledge.',
          'Each KB pins its embedding provider, model, and vector dimension at creation so every chunk inside it stays mutually comparable. The default is the Azure OpenAI text-embedding-3-small model (1536 dimensions).',
          'Knowledge Bases live in the left sidebar under "Knowledge Bases". They are per-app — an agent can only ever search knowledge bases belonging to the app it runs in.',
        ],
        tips: [
          'Use one KB per topic or audience (e.g. "Support FAQ", "HR Policies") so you can attach exactly the right knowledge to each agent.',
        ],
      },
      {
        title: 'Prerequisite: Embeddings Integration',
        content: [
          'Turning text into embeddings requires an Azure OpenAI (embeddings) integration. Configure it under Integrations before adding documents.',
          'The integration needs an API key, the resource endpoint, the embedding model (deployment name), and the API version.',
          'If no app-level integration is set, Pike falls back to the platform-wide Azure OpenAI settings (used in dev / single-tenant deployments).',
          'When embeddings are not configured, adding a document fails and the document is marked "failed" with an explanatory error; agent search degrades gracefully to an empty result rather than erroring.',
        ],
        warnings: [
          'Embeddings are produced by Azure OpenAI, not Anthropic — Claude has no embeddings API. The KB feature will not work until an Azure OpenAI embeddings integration (or the platform fallback) is configured.',
        ],
      },
      {
        title: 'Creating a Knowledge Base',
        content: [
          'Go to Knowledge Bases in the sidebar and click "New knowledge base".',
          'Enter a name (required) and an optional description of what it contains.',
          'Click Create — you are taken straight to the knowledge base where you can start adding sources.',
          'Creating a knowledge base requires the knowledge_base "create" permission (Admins by default).',
        ],
      },
      {
        title: 'Adding Sources',
        content: [
          'Open a knowledge base and add documents in one of two ways.',
          'Add text — click "Add text", give the source a title and paste the body content. Use this for snippets, notes, or content you copy from elsewhere.',
          'Upload file — click "Upload file" and pick a file. Supported types: .txt, .md, .csv, .xlsx, .xls, and .pdf. The maximum file size is 50 MB.',
          'Text is extracted automatically: spreadsheets (CSV/Excel) are flattened to text, PDFs are text-extracted page by page, and plain text / markdown are read directly.',
          'Each source is then chunked, embedded, and stored. Adding sources requires the knowledge_base "edit" permission.',
        ],
        tips: [
          'Give each source a descriptive title — the title is what the agent cites and what you see in the retrieval results.',
          'For scanned PDFs with no embedded text layer, extraction may return little or nothing — prefer text-based PDFs or paste the content directly.',
        ],
      },
      {
        title: 'How Ingestion Works (chunking & embeddings)',
        content: [
          'Each document is split into overlapping chunks using a sliding window (about 2,000 characters per chunk with ~200 characters of overlap by default, set per knowledge base), preferring paragraph and sentence boundaries and keeping tables whole.',
          'Every chunk is embedded and stored as a vector. Retrieval compares the question\'s embedding against these chunk vectors using cosine similarity.',
          'A document can produce up to 800 chunks; extracted text beyond roughly 2 MB is truncated. Very large documents are therefore best split into focused sources.',
          'Ingestion runs immediately when you add a source. Each document shows a status: pending, processing, ready, or failed, along with its chunk count and character count.',
          'A "failed" document displays the error (for example, missing embeddings integration). Fix the cause, then reindex it.',
        ],
      },
      {
        title: 'Managing Documents',
        content: [
          'The knowledge base page lists every source with its title, type (pasted text or file), chunk count, character count, and status badge.',
          'Reindex — click the refresh icon on a document to re-chunk and re-embed it from the stored text. Use this after fixing a failed ingest (e.g. once the embeddings integration is configured).',
          'Delete — click the trash icon to remove a document. Its chunks and embeddings are deleted with it.',
          'Both reindex and delete require the knowledge_base "edit" permission.',
        ],
      },
      {
        title: 'Testing Retrieval',
        content: [
          'Once at least one document is "ready", a "Test retrieval" box appears on the knowledge base page (it requires the knowledge_base "run" permission).',
          'Type a question and click Search to preview exactly what an agent would retrieve — the top matching passages, each with its source title and a similarity score.',
          'This uses the same retrieval path the agent\'s search tool uses, scoped to this one knowledge base, so it is a faithful preview of what the agent will see.',
          'A higher score means a closer semantic match. If results look off, add more or better-titled source content and reindex.',
        ],
        tips: [
          'Use the playground to sanity-check coverage before pointing an agent at a KB — if your test questions return weak matches, the agent will too.',
        ],
      },
      {
        title: 'Letting an Agent Use a Knowledge Base',
        content: [
          'Agents use two tools: "List Knowledge Bases" (ai_builder.list_knowledge_bases) to discover the app\'s knowledge bases, and "Search Knowledge Base" (ai_builder.search_knowledge_base) to search one of them by name. Attach both to an agent — for example, ask the App Builder to create a support / Q&A agent and include the knowledge base tools.',
          'A search always targets a single named knowledge base — the agent lists the available knowledge bases first and picks one. An optional per-agent allow-list can restrict which knowledge bases an agent can see and search.',
          'The tool returns the top passages with their source titles so the agent can cite them. If nothing relevant is found (or embeddings are unavailable), it returns no results and the agent is instructed to say it doesn\'t have that information rather than inventing an answer.',
          'Search is always hard-scoped to the current app — an agent can never read documents from another app, even with a name match.',
        ],
        examples: [
          'A support agent with the search tool answers "What is our refund window?" by retrieving and quoting the "Refund policy" document.',
          'An onboarding agent restricted to the "HR Policies" KB answers benefits questions without pulling from unrelated product docs.',
        ],
      },
      {
        title: 'Deleting a Knowledge Base',
        content: [
          'From the Knowledge Bases list, hover a knowledge base card and click the trash icon.',
          'Deleting a knowledge base permanently removes it along with all of its documents and their embeddings.',
          'Deleting a knowledge base requires the knowledge_base "delete" permission.',
        ],
        warnings: [
          'Deletion is irreversible — the documents and all embeddings are dropped. Any agent configured to search it will simply find nothing afterward.',
        ],
      },
    ],
  },

  // ─── RULES (unified engine) ──────────────────────────────────────────────
  {
    id: 'rules',
    title: 'Rules (unified engine)',
    icon: ScrollText,
    color: 'text-purple-400',
    summary: 'Rules are reusable, library-defined logic that runs in four flavors — validation, default, visibility, and formula. Define a rule once in the Rules library, then attach it to one or more form fields, grid columns, or table-level scopes. The same predicate can guard a form submission, fill defaults in a data grid, and gate a workflow branch — no duplicated logic across surfaces.',
    topics: [
      {
        title: 'Back a rule with a SQL View',
        content: [
          'Instead of hand-writing SQL, a validation or formula rule can reference a saved SQL View: pick it from the dropdown in the Rule editor and use Preview to run it.',
          'As a formula, the View executes per record (bind values with :id / :<column>) and its first column fills the bound DataGrid/Form column. The editor preview flags whether the View returns a single column (a valid formula).',
        ],
        tips: [
          'The App Builder agent can create a View (create_view) and link a rule to it (create_rule with a view_name).',
        ],
      },
      {
        title: 'The four rule kinds',
        content: [
          'Validation — Rejects the record when the predicate matches the bad state. Fires on insert / update / delete (per the binding\'s fire_on flag). The predicate IS the failure condition: "age > 60" means "fail when age > 60", NOT "require age > 60".',
          'Default — Populates one or more column values when the rule fires. Use field assignments (one rule writes many columns) gated by an optional when-clause. Only fills columns that are currently null/empty — never overwrites existing values.',
          'Visibility — Shows or hides one or more form fields based on the current form state. Evaluated client-side as the user types. Does not affect the saved record — only the UI.',
          'Formula — Computes derived column values at read time. Supports multiple target columns per rule (field assignments). Errors are surfaced as #ERROR cells with a hover tooltip instead of silently rendering null.',
        ],
        tips: [
          'Each rule has a `kind` chosen at creation. Switching kinds later is allowed but the editor will hide/show the relevant fields.',
        ],
      },
      {
        title: 'Authoring a rule',
        content: [
          'Open the Rules library from the left sidebar and click "+ New Rule".',
          'Pick the kind (validation / default / visibility / formula), the severity (error / warning / info — affects validation only), and the scope table (the table the rule\'s clauses reference).',
          'Authoring controls swap based on kind — see the kind-specific topics below for each one.',
          'The shared "When" clause (condition_json) is available for every kind — it gates the rule\'s firing. Leave empty to fire unconditionally.',
          'Click "Run Preview" in the right pane to test the rule against a sample JSON row. The "Generate sample" button auto-fills one entry per scope-table column, typed by field_type.',
          'Click Save to persist the rule. Save also triggers a fresh preview against the in-memory predicate so you always see results from the current edit, not the previously-saved version.',
        ],
        tips: [
          'Folder — Optional grouping tag used to organize the Rules list (e.g. "Billing", "Customer onboarding"). Plain string, no separate folders table.',
        ],
      },
      {
        title: 'Validation kind — structured vs SQL predicate',
        content: [
          'Toggle between Structured and SQL modes in the predicate editor.',
          'Structured — Visual condition tree. ALL / ANY groups, NOT wrapper, and per-leaf operators: eq / neq / gt / gte / lt / lte / contains / not_contains / starts_with / ends_with / regex / empty / not_empty. Numeric operators auto-coerce string inputs. No SQL needed.',
          'SQL — Raw SQL predicate with `{table}` for the physical table name and `:param_name` placeholders for column values. The rule fails if the SELECT returns any rows.',
          'Both modes share the "Bad state = predicate true" convention. To validate "age must be between 20 and 60", write the bad state: structured "(age < 20) OR (age > 60)", or SQL "SELECT 1 WHERE :age < 20 OR :age > 60".',
          'Numeric comparisons against null/empty values return false (matches SQL three-valued logic) — so a rule like "age > 60" doesn\'t accidentally fail every row with a missing age.',
          'AI Assist chat (right-side panel in SQL mode) lets you iteratively refine the SQL by describing what you want in plain English — the chat keeps context across turns.',
        ],
        examples: [
          'Structured: ALL → "end_date" lt "start_date"  → fail when end is before start.',
          'SQL: SELECT 1 FROM {table} WHERE email = :email AND id != :id   → unique email (ignores current record on update).',
          'SQL: SELECT 1 WHERE :discount > 100 OR :discount < 0   → discount must be 0–100.',
        ],
      },
      {
        title: 'Default kind — field assignments and when-clause',
        content: [
          'Field Assignments — list of `{field, value}` pairs that the rule writes when it fires. One rule can populate multiple columns in a single firing.',
          'Value templates support token substitutions: `{{user_id}}` (current actor), `{{today}}` (today\'s date), `{{now}}` (timestamp), `{{uuid}}` (new UUID), `{{record.field_name}}` (any column of the current row).',
          'When clause — optional gate evaluated against the in-flight row. Empty = always fire (subject to the "only fill empty columns" guard).',
          'Defaults never overwrite a column that already has a non-empty value. On create, they fill any null column; on update they only fill columns the caller is editing AND that are empty (column-scoped bindings) or any null column on the existing row (table-scoped bindings).',
          'Preview shows two states: "WOULD FIRE" (blue) with the resolved field→value map, or "WOULD NOT FIRE" (yellow) when the when-clause evaluates false.',
        ],
        examples: [
          'Set assigned_to to the current user when status changes to "open": when = "status eq open", assignments = [{assigned_to: "{{user_id}}"}].',
          'Stamp due_date 7 days out on create: when = empty, assignments = [{due_date: "{{today}}+7d"}].',
          'Bulk-default several fields: assignments = [{status: "draft"}, {priority: 3}, {assigned_to: "{{user_id}}"}].',
        ],
      },
      {
        title: 'Visibility kind — show/hide form fields',
        content: [
          'Build a condition tree against the current form values. When true, the bound field(s) render; when false, they are hidden and their values are not submitted.',
          'Use the Targets list to apply one rule to several form fields at once (e.g. one "show shipping fields" rule that hides ten fields in one go).',
          'Visibility runs entirely in the browser — there is no server-side preview. To test, bind the rule to a form field and open the form preview.',
        ],
      },
      {
        title: 'Formula kind — derived columns at read time',
        content: [
          'Field Assignments — `{field, expression}` pairs. One rule can compute several derived columns (e.g. full_name, initials, display_id all from first_name + last_name). Formula rules are field-assignment only — there is no single-expression fallback.',
          'Expression syntax: `{column_name}` references the current row\'s value, plus arithmetic and a safe subset of Python operators. Examples: `{first_name} + " " + {last_name}` , `{qty} * {unit_price}`.',
          'Arithmetic is null-safe — a blank or missing operand is treated as 0, so `{qty} * {unit_price}` works even when a cell is empty (no COALESCE wrapper needed).',
          'AI assist — click the sparkles icon on a field-assignment row to describe the formula in plain English; the assistant drafts the expression and validates it before inserting it into the row.',
          'When clause — gates the computation per row. If false the formula does not run and the cell keeps whatever value already exists.',
          'Errors are surfaced. If an expression throws (division by zero, unknown column, type mismatch), the cell renders as a red `#ERROR` badge with the message in the hover tooltip. The error is also captured in the record\'s `_formula_errors` map.',
          'SQL escape hatch — for cross-table joins / aggregates / subqueries, the rule has a `formula_sql` field. Currently stored only; the per-row runtime evaluator is a follow-up.',
          'Preview shows "COMPUTED" (blue) with the resolved values per assigned field, or "WOULD NOT RUN" (yellow) when the when-clause is false.',
        ],
      },
      {
        title: 'Attaching a rule (bindings)',
        content: [
          'A rule by itself does nothing — it must be bound to a scope before it fires. The same rule can be bound to multiple scopes simultaneously.',
          'Form field — open Form Builder, click the shield icon on a field card, attach from the rule library. Bound rules show as a chip on the field.',
          'Grid column — open DataGrid Builder, expand the column (click its name) and use its rule pickers to attach. The binding\'s scope_id is the column name; defaults / validations fire on cell save for that column.',
          'Row-level (table) — DataGrid Builder has a "Row-level rules" picker below the columns. Bindings here fire on every row save regardless of which column was edited. Use for cross-field validations ("end_date > start_date") and row-level defaults that populate other columns when one changes.',
          'Workflow step — bind a rule to a workflow branch condition. The branch only fires when the rule passes.',
          'Each binding has its own flags: fire_on (always / create / update / delete), only_on_change (skip when the column value did not actually change), and disabled (mute without detaching).',
        ],
        tips: [
          'The same rule attached at form_field, grid_column, AND table simultaneously is fine — define the predicate once, attach it wherever you want it enforced.',
        ],
      },
      {
        title: 'Show Violators',
        content: [
          'On a validation rule with a structured or SQL predicate, click "Show Violators" in the rule editor to list every existing row that currently fails the rule.',
          'Useful before binding — confirm the rule catches what you intended and surface dirty data already in the table for batch correction.',
          'Returns up to 25 rows with the failure context. For large tables, paginate or refine the predicate.',
        ],
      },
      {
        title: 'AI Assist (validation SQL)',
        content: [
          'In SQL mode the right-side panel has an "AI Assist" chat. Describe the validation rule in plain English; the model drafts SQL grounded in your scope table\'s columns and types.',
          'Iterate by sending follow-ups in the same chat — the conversation history is sent on every turn so refinements like "tighten the regex" or "also exclude soft-deleted rows" work naturally.',
          'Each assistant turn that contains a SQL fence gets an "Apply to editor" button that pushes the snippet into the predicate editor.',
        ],
      },
    ],
  },

  // ─── DATAGRIDS ───────────────────────────────────────────────────────────
  {
    id: 'data-grids',
    title: 'DataGrids',
    icon: Table,
    color: 'text-cyan-400',
    summary: 'DataGrids are configurable, savable views of a table. Each grid carries its own column layout, save mode (cell / row / batch), row-level rules, lookups, and column overrides. Unlike the raw Tables page, grids are first-class building blocks: embeddable in forms (replacing the legacy Child Sections), placeable on Pages as widgets, and individually export/importable.',
    topics: [
      {
        title: 'Tab navigation, hidden system columns & constraint chips',
        content: [
          'While editing, Tab / Shift+Tab moves to the next / previous editable cell (wrapping to the next row at the end) instead of leaving the grid.',
          'New grids hide the system/audit columns (id, created_at, updated_at, created_by, …) by default — re-show any of them from the grid builder\'s column list.',
          'The grid builder shows Required / Unique / Indexed chips beside each column so its constraints are visible at a glance.',
        ],
      },
      {
        title: 'Creating a DataGrid',
        content: [
          'Open DataGrids in the sidebar and click "+ New DataGrid".',
          'Pick a source table — the grid surfaces every column on that table by default. Columns can be hidden, reordered, relabeled, and re-typed without changing the underlying schema.',
          'Give the grid a name (shown in the sidebar and embedded contexts).',
          'The DataGrid Builder opens with a two-pane layout: settings on the left, column list on the right.',
        ],
      },
      {
        title: 'Save modes — cell / row / batch',
        content: [
          'Cell — every edit commits immediately on blur. Best for spreadsheet-style data entry where each change is independent.',
          'Row — edits queue per row and commit when the user moves focus to a different row. Useful when several cells need to be consistent together.',
          'Batch — all edits stay in a pending state until the user clicks "Save all". Use when authoring multiple rows offline-style.',
          'Validation and default rules fire on each commit, regardless of mode. In batch mode, failures are aggregated per row and the failing rows stay pending so the user can fix and retry.',
          'Failures surface as a red banner above the grid with the rule\'s error_message_template (or default text). Banner is dismissible.',
          '"Add record" stages a NEW row client-side in every mode — nothing is created on the server until the row has all required fields filled. It commits on row exit (cell/row modes) or with the unsaved-changes bar\'s "Save all" (shown in every mode while rows are staged); the bar\'s Discard drops staged rows, asking first when they contain typed data.',
          'Duplicate — select one or more rows with the checkboxes and click Duplicate in the selection bar; an unsaved copy is staged directly beneath each source row (formula, sequence, and system columns get fresh values on save; unique columns start blank since a copied value could never save). Save or discard them like any staged row.',
          'Unsaved-changes guard — pagination, search, sort, filters, and view switches prompt before discarding staged rows or pending edits; closing the tab warns via the browser. A record saved under an active search stays visible (pinned) until the search or page changes.',
        ],
      },
      {
        title: 'Column overrides',
        content: [
          'Each column row in the Builder has overrides that affect display only — none of these change the underlying field\'s type or storage.',
          'Display label — what shows in the column header (defaults to the field label).',
          'Render as — re-type the cell renderer. Useful for surfacing a text column as a lookup dropdown, or showing a number as currency.',
          'Width — fixed pixel width (defaults to auto).',
          'Linked form — when set, clicking the cell value opens that form pre-loaded with the row, instead of editing inline.',
          'Hidden toggle — eye icon hides the column without removing it.',
          'Lookup source — when "Render as" is Lookup, choose which Lookup definition drives the dropdown values.',
          'Read-only — the pencil icon on a column makes that column read-only in the grid: cells display but can\'t be edited inline. This is independent of the grid\'s overall editability and of role-based field permissions.',
          'Click a column\'s name to expand its advanced configuration — lookup source, column mapping, linked-form mapping, relation settings, and rules. Only columns with configurable options show the expander.',
        ],
      },
      {
        title: 'Pulling in related data (column mapping)',
        content: [
          'A column rendered as a Lookup, or linked to another table (a relation / "Table Link" column), can pull extra columns from the chosen record into OTHER columns of the same row — a lightweight join.',
          'Lookup → grid: after setting a column\'s Lookup source, open "Column mapping (lookup → grid)" and map lookup columns (value, label, or any extra/aliased column the lookup returns) to target grid columns. Picking an option writes all the mapped values into the row in one save.',
          'Relation / Table Link → grid: the "Related table" picker links the column to a table — for a real foreign key the table is detected automatically and shown read-only; for a non-FK column you can pick any table in the app. Then map columns from the related table to grid columns, and choosing a related record copies those values across.',
          'Mapped target columns auto-display their value before you even pick — an empty mapped cell shows the value resolved from the row\'s current selection (read-only until you edit it).',
          'Every mapping row has an eye toggle — hide a mapping to stop it pulling its column through, without deleting it.',
        ],
        examples: [
          'A line-item grid\'s "Product" lookup maps the product\'s price and SKU into the row\'s Price and SKU columns automatically.',
          'An "Employee" relation column maps the employee\'s name and number into the row so they\'re visible without opening the linked record.',
        ],
      },
      {
        title: 'Attaching rules to columns and rows',
        content: [
          'Click a column\'s name to expand it, then use its rule pickers. A formula column gets a dedicated "Formula Rule" tab alongside the "Column Rules" picker; attach any rule from the library — validation, default, formula. The binding\'s scope_id is the column name.',
          'Validation rules attached to a column fire only when that column is being written (cell save) — editing other cells on the same row does not trigger them.',
          'Default rules attached to a column fill the column when it is empty AND being written.',
          'Formula rules attached to a column override the column\'s display value at read time.',
          'Below the columns is the "Row-level rules" picker (scope=table). Bindings here fire on every row save regardless of which column the user touched. Use for cross-field validations and for default rules that should populate column B when column A changes.',
          'Per-binding flags: fire_on (always / create / update / delete), only_on_change (skip when column value did not actually change), disabled (mute without detaching).',
        ],
        examples: [
          'Validation on "email" column: predicate "email does not match a valid email regex" → blocks save when email is malformed.',
          'Row-level default: when = "status changed to closed", assignments = [{closed_at: "{{now}}"}, {closed_by: "{{user_id}}"}].',
          'Column formula: bind a formula rule with expression "{first_name} + \' \' + {last_name}" to a "full_name" column.',
        ],
      },
      {
        title: 'Embedding a grid in a Form',
        content: [
          'Replaces the legacy "Child Section" pattern. Forms now embed full DataGrids as child sections via the "Related Grids" panel.',
          'A grid is embeddable in a form when its source table has a one-to-many relationship with the form\'s source table.',
          'When embedded, the grid is automatically filtered to the parent record. Adding a child row auto-fills the FK column with the parent id.',
          'All rule bindings (column + row-level) on the grid continue to fire when used as a form child — predicates run on each child-row save.',
          'Cell / row / batch save mode on the grid carries over into the embedded context.',
        ],
      },
      {
        title: 'Placing a grid on a Page',
        content: [
          'In the Page Builder, drag the "DataGrid" widget onto the canvas and pick which grid to render.',
          'Embedded grids honor the page\'s URL parameters — pass `?parent_id=...` to scope the grid to a specific parent record.',
          'Title bar can be hidden via the widget settings for a tighter dashboard look.',
          'Multiple grids on the same page can coexist; each maintains its own pagination, sort, and filter state.',
        ],
      },
      {
        title: 'Saved views',
        content: [
          'Inside a grid, configure filters / sort / hidden columns / column widths / column order to taste, then click "Save view" to persist the current state as a named view.',
          'Mark one view per grid as Default — opening the grid loads that view first.',
          'Views are per-grid (not shared between grids on the same table) so different audiences can have different defaults on the same data.',
        ],
      },
      {
        title: 'Bulk delete & inline create',
        content: [
          'Select rows via the checkbox column header, then click the trash icon in the toolbar to bulk-delete. Validations fire per row; partial failure surfaces in the banner.',
          'Click "+ Add Record" to insert a blank row inline. Default rules (column-scoped on touched columns, table-scoped unconditionally on create) auto-populate the row.',
          'For embedded grids in forms, "+ Add Record" auto-fills the FK to the parent record.',
        ],
      },
    ],
  },

  // ─── MEMBERS & ROLES ─────────────────────────────────────────────────────
  {
    id: 'members',
    title: 'Members & Roles',
    icon: Users,
    color: 'text-yellow-400',
    summary: 'Control who can access your app and what they are allowed to do. Pike has three built-in roles (Admin, Contributor, Viewer) and supports fully customisable roles with field-level and row-level security.',
    topics: [
      {
        title: 'Built-in Roles',
        content: [
          'Admin — Full access to everything: create/edit/delete tables and fields, manage members and roles, configure workflows, view and modify all records, publish the app. Every app has at least one Admin.',
          'Contributor — Can view, create, edit, and delete records. Can submit forms. Cannot modify the app schema (tables, fields, relationships), cannot manage members or roles, cannot publish.',
          'Viewer — Read-only access. Can view records, reports, dashboards, and forms. Cannot create, edit, or delete any records.',
          'Built-in roles cannot be deleted or renamed, but you can create Custom Roles that extend or restrict them.',
        ],
      },
      {
        title: 'Inviting Members',
        content: [
          'Go to Members in the sidebar and click "Invite Member".',
          'Enter the invitee\'s email address.',
          'Choose their role from the dropdown (Admin, Contributor, Viewer, or any custom role).',
          'Click "Send Invite". The user receives an email with an accept link.',
          'Pending invitations appear in the Members list with a "Pending" badge. You can cancel a pending invite at any time.',
          'Once the user accepts, they appear as an active member with immediate access based on their role.',
          'You can change a member\'s role at any time from the Members list → role dropdown.',
          'Removing a member revokes their access immediately but does not delete their records.',
        ],
        tips: [
          'An invited user must have (or create) a Pike account before they can accept. If the email is not registered, they see a registration prompt on the accept page.',
        ],
      },
      {
        title: 'Custom Roles',
        content: [
          'Go to Roles in the sidebar and click "New Role".',
          'Give the role a name and optional description.',
          'Use the Permission Matrix to toggle permissions per resource type and action:',
          '  — Resources: Tables, DataGrids, Forms, Reports, Pages, Workflows, Rules, Kanbans, Charts, Maps, Schedules, Lookups, Views, AI',
          '  — Actions: View, Create, Edit, Delete (Run on resources that support it — forms, reports, workflows, schedules, views, AI)',
          'DataGrids and Rules are separate resources from their underlying tables — a member can be granted view-only on a grid while still having edit on the table\'s records, or denied access to the Rules library while keeping table edit rights.',
          'Rules do not have a Run action since they fire automatically via bindings rather than being directly invoked.',
          'Start from a built-in role as a template by cloning it (Roles → Clone icon).',
          'Save the role, then assign it to members when inviting or from the Members list.',
        ],
      },
      {
        title: 'Field-Level Permissions',
        content: [
          'Field permissions restrict access to specific fields for members with a custom role.',
          'Open a Custom Role → Field Permissions tab.',
          'Select a table and then configure each field: Hidden (field not visible at all) or Read-Only (visible but not editable).',
          'Hidden fields are stripped from API responses — they cannot be accessed even via direct API calls.',
          'Read-Only fields are visible in grids and forms but the UI prevents editing, and the server rejects updates to those fields.',
          'Field permissions stack on top of table-level permissions.',
        ],
        examples: [
          'Sales reps see the Salary field as hidden. Only HR managers can see it.',
          'Viewers can read the "Internal Notes" field but cannot edit it.',
          'Contributors cannot see or edit the "Cost Price" field — only managers can.',
        ],
      },
      {
        title: 'Row-Level Security',
        content: [
          'Row-Level Security (RLS) restricts which records a member can see or modify, based on a filter expression.',
          'Open a Custom Role → Row Security tab.',
          'Add a filter for a table: choose a field, operator, and value.',
          'Special value "current_user" resolves to the ID of the logged-in user.',
          'The filter is injected as a SQL WHERE clause for all queries on that table for members with this role.',
          'Members subject to RLS cannot see or query records that do not match the filter.',
          'RLS filters cannot be overridden by users — they are enforced server-side.',
        ],
        examples: [
          '"Assigned To" = current_user — sales reps only see their own leads.',
          '"Region" = "EMEA" — regional managers only see their region\'s data.',
          '"Is Active" = true — users only see active records, not archived ones.',
        ],
        tips: [
          'RLS is enforced across all access paths: grid view, forms, reports, API, and AI chat.',
        ],
      },
    ],
  },

  // ─── PUBLISHING ──────────────────────────────────────────────────────────
  {
    id: 'publishing',
    title: 'Publishing & Versions',
    icon: GitBranch,
    color: 'text-sky-400',
    summary: 'Apps exist in two states: Draft (work in progress, only visible to Admins) and Published (live version accessible to all members). Every publish creates a versioned snapshot you can view and revert to.',
    topics: [
      {
        title: 'Offline-ready published portal',
        content: [
          'The published portal is an installable PWA. Writes made while offline are queued in a local outbox and replayed automatically when the connection returns, so users can keep entering data without a network.',
        ],
      },
      {
        title: 'Draft vs Published',
        content: [
          'When you create an app or make changes to it, it is in Draft state.',
          'Draft changes — new tables, fields, forms, workflows — are visible only to Admins.',
          'Contributors and Viewers always see the last Published version.',
          'A "Draft Changes" badge appears in the topbar when there are unpublished changes.',
          'To make your changes available to all members, you must publish.',
        ],
      },
      {
        title: 'Publishing an App',
        content: [
          'Click the "Publish" button in the topbar or navigate to Publishing in the sidebar.',
          'The Schema Diff panel shows a structured summary of every change since the last publish: fields added, removed, renamed; forms added/modified; workflows enabled/disabled; etc.',
          'Review the diff carefully before confirming — publishing is immediate.',
          'Add optional release notes in the text box to document what changed in this version.',
          'Click "Confirm Publish". The app is published instantly — all members see the new version.',
          'The version counter increments (v1, v2, v3…) with each publish.',
        ],
        tips: [
          'Use release notes to communicate changes to your team: "Added invoice approval workflow. All contributors now see the Approve button on invoice records."',
        ],
      },
      {
        title: 'Version History',
        content: [
          'The Publishing page shows a timeline of all published versions.',
          'Each version entry shows: version number, publish date, publisher (user), and release notes.',
          'Click "View Snapshot" on any version to see the full schema as it was at that point in time.',
          'Click "Revert" to roll back the app to a previous version. A new version entry is created (e.g. "v5 — reverted to v2") to maintain the full history.',
          'Reverting affects the app schema (tables, fields, forms, etc.) but does not affect record data.',
        ],
        warnings: [
          'Reverting removes fields or components added since the target version. Make sure members know about the revert to avoid confusion.',
        ],
      },
      {
        title: 'Published Portal',
        content: [
          'Published apps have a public portal URL that can be shared with members.',
          'The portal URL format is: /published/{org_id}/{app_id}',
          'The portal shows only published content — draft changes are never visible.',
          'Members access the portal with their normal login credentials.',
          'App pages set as the home screen are shown first when the portal loads.',
        ],
      },
    ],
  },

  // ─── EXPORT / IMPORT ─────────────────────────────────────────────────────
  {
    id: 'export-import',
    title: 'Export & Import Apps',
    icon: Download,
    color: 'text-fuchsia-400',
    summary: 'Move an app — and, separately, the organization\'s data model — between organizations or environments as .zip bundles. Useful for templates, backups and environments without a promotion pipeline.',
    topics: [
      {
        title: 'Two Bundles',
        content: [
          'Tables belong to the organization, not to an app, so there are two bundles.',
          'Data model bundle — tables, fields, relationships, and the records and files you opt in to, per table. Tables › More › "Export data model".',
          'App bundle — forms, pages, reports, views, workflows, agents, tools, rules, roles and knowledge bases, plus a list of the tables it needs. It carries no schema and no rows.',
          'A clean target therefore takes two steps, in order: import the data model, then the app.',
        ],
      },
      {
        title: 'Exporting an App',
        content: [
          'On the org Home (Apps list), hover the app card and choose "Export app".',
          'The dialog lists what is always included and the data model version the app is bound to.',
          'Optional: "Include attachments" and "Include knowledge base embeddings" (without embeddings the target re-embeds the text with its own settings).',
          'Click "Download" to save the .zip.',
        ],
        tips: [
          'Export before a large change as a backup, or use a well-built app as a template for others.',
        ],
      },
      {
        title: 'Importing an App',
        content: [
          'From the org Home, click "Import App" and choose the .zip.',
          'Choose "Create a new app" or "Update the existing app", and Merge or Replace for existing records.',
          'Review the plan — what will be created, replaced or left alone — then click Import (or Update App).',
          'The bundle binds to the target organization\'s tables by name; if one is missing the import is refused and names it. Import the data model first.',
          'New workflows arrive off. Problems that need attention are listed on an "Imported with warnings" screen.',
        ],
      },
      {
        title: 'What Is and Is Not Exported',
        content: [
          'Exported: the app\'s forms, pages and widgets, reports, SQL views, workflows and triggers, agents, tools, MCP servers, rules, roles with field and row security, lookups and knowledge-base text.',
          'Not exported: secrets and integration keys, members, run and audit history, chat history, and runtime bindings — set those up in the target.',
          'Record data travels only in the data model bundle, for the tables you opt in.',
        ],
        warnings: [
          'Where an environment receives versions only by promotion, imports are switched off; use Publishing › Promote instead.',
        ],
      },
    ],
  },

  // ─── NOTIFICATIONS ───────────────────────────────────────────────────────
  {
    id: 'notifications',
    title: 'Notifications',
    icon: Bell,
    color: 'text-orange-300',
    summary: 'In-app notifications tell you about workflow messages, approvals waiting for you, promotion outcomes and shared-data events — without leaving the platform.',
    topics: [
      {
        title: 'Viewing Notifications',
        content: [
          'Click the bell icon in the top-right corner of the application to open the notifications panel.',
          'Go to Notifications in the workspace sidebar to see the full notification history.',
          'Unread notifications are highlighted. Click a notification to mark it as read.',
          'Click "Mark All Read" to clear all unread indicators at once.',
        ],
      },
      {
        title: 'What Triggers Notifications',
        content: [
          'Workflow "Notification" steps — sent to all members, one user, or the user in a record field.',
          'Workflow "Approval" steps — the approver gets Approve and Reject buttons in the bell.',
          'Promotions — the requester hears whether a promotion was approved, rejected or failed.',
          'Shared data — share requests, decisions, revokes and column changes reach the admins of both organizations.',
        ],
      },
    ],
  },

  // ─── APP SETTINGS ────────────────────────────────────────────────────────
  {
    id: 'settings',
    title: 'App Settings',
    icon: Settings,
    color: 'text-gray-400',
    summary: 'Configure your app\'s name, description, icon, home page, and advanced options. Only Admins can access App Settings.',
    topics: [
      {
        title: 'General Settings',
        content: [
          'Go to Settings in the sidebar.',
          'App Name — Change the display name of the app. The new name is visible to all members immediately.',
          'Description — Add or update a short description shown in the app list.',
          'Icon — Choose an icon from the icon picker. The icon appears in the app list and sidebar.',
          'Icon Color — Choose a colour for the icon background.',
          'Display Name — An alternative name shown in the app header (optional).',
          'Home Page — Set a specific Page (Dashboard) to load when members open the app. If not set, the default app overview is shown.',
        ],
      },
      {
        title: 'Export App',
        content: [
          'The Export section is at the bottom of General Settings.',
          'Click "Export App" to download the full app schema as a portable JSON bundle.',
          'See the Export & Import Apps section of this guide for full details.',
        ],
      },
      {
        title: 'Danger Zone',
        content: [
          'The Danger Zone section contains destructive actions that cannot be undone.',
          'Delete App — Permanently deletes the app, all its tables, all its records, all its forms, workflows, and every other component.',
          'You must type the app name exactly to confirm deletion.',
          'Deletion removes all physical database tables for this app — data cannot be recovered.',
        ],
        warnings: [
          'Export the app before deleting it if you might need it again in the future.',
          'Deleting an app does not affect shared tables owned by other apps — only this app\'s owned tables are dropped.',
        ],
      },
    ],
  },
]

// ─── UI Components ────────────────────────────────────────────────────────────

function TopicCard({ topic }: { topic: Topic }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="border border-border rounded-lg overflow-hidden">
      <button
        onClick={() => setOpen(o => !o)}
        className="w-full flex items-center justify-between px-4 py-3 text-left hover:bg-muted/30 transition-colors"
      >
        <span className="text-sm font-medium text-foreground">{topic.title}</span>
        {open
          ? <ChevronDown className="h-4 w-4 text-muted-foreground shrink-0" />
          : <ChevronRight className="h-4 w-4 text-muted-foreground shrink-0" />}
      </button>
      {open && (
        <div className="px-4 pb-4 border-t border-border bg-muted/10">
          <ul className="mt-3 space-y-2">
            {topic.content.map((line, i) => (
              <li key={i} className="flex gap-2 text-sm text-muted-foreground">
                <span className="shrink-0 h-1.5 w-1.5 rounded-full bg-primary/60 mt-[7px]" />
                <span>{line}</span>
              </li>
            ))}
          </ul>

          {topic.examples && topic.examples.length > 0 && (
            <div className="mt-3 p-3 rounded-md bg-muted/30 border border-border">
              <p className="text-xs font-semibold text-muted-foreground mb-1.5">Examples</p>
              <ul className="space-y-1">
                {topic.examples.map((ex, i) => (
                  <li key={i} className="text-xs text-foreground font-mono bg-background/60 rounded px-2 py-1">{ex}</li>
                ))}
              </ul>
            </div>
          )}

          {topic.tips && topic.tips.length > 0 && (
            <div className="mt-3 p-3 rounded-md bg-primary/5 border border-primary/20">
              <p className="text-xs font-semibold text-primary mb-1">Tips</p>
              <ul className="space-y-1">
                {topic.tips.map((tip, i) => (
                  <li key={i} className="text-xs text-muted-foreground">💡 {tip}</li>
                ))}
              </ul>
            </div>
          )}

          {topic.warnings && topic.warnings.length > 0 && (
            <div className="mt-3 p-3 rounded-md bg-destructive/5 border border-destructive/20">
              <p className="text-xs font-semibold text-destructive mb-1">⚠ Important</p>
              <ul className="space-y-1">
                {topic.warnings.map((w, i) => (
                  <li key={i} className="text-xs text-muted-foreground">{w}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function SectionCard({ section, searchQuery }: { section: Section; searchQuery: string }) {
  const [expanded, setExpanded] = useState(false)
  const Icon = section.icon

  const matchesSearch = !searchQuery || (
    section.title.toLowerCase().includes(searchQuery.toLowerCase()) ||
    section.summary.toLowerCase().includes(searchQuery.toLowerCase()) ||
    section.topics.some(t =>
      t.title.toLowerCase().includes(searchQuery.toLowerCase()) ||
      t.content.some(c => c.toLowerCase().includes(searchQuery.toLowerCase())) ||
      (t.examples ?? []).some(e => e.toLowerCase().includes(searchQuery.toLowerCase())) ||
      (t.tips ?? []).some(tip => tip.toLowerCase().includes(searchQuery.toLowerCase()))
    )
  )

  if (!matchesSearch) return null

  return (
    <div id={section.id} className="rounded-xl border border-border bg-card overflow-hidden">
      <button
        onClick={() => setExpanded(e => !e)}
        className="w-full flex items-start gap-4 p-5 text-left hover:bg-muted/20 transition-colors"
      >
        <div className={`mt-0.5 shrink-0 ${section.color}`}>
          <Icon className="h-5 w-5" />
        </div>
        <div className="flex-1 min-w-0">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-base font-semibold text-foreground">{section.title}</h2>
            <div className="flex items-center gap-2 shrink-0">
              <span className="text-xs text-muted-foreground/60">{section.topics.length} topics</span>
              {expanded
                ? <ChevronDown className="h-4 w-4 text-muted-foreground" />
                : <ChevronRight className="h-4 w-4 text-muted-foreground" />}
            </div>
          </div>
          <p className="mt-1 text-sm text-muted-foreground">{section.summary}</p>
        </div>
      </button>

      {expanded && (
        <div className="px-5 pb-5 border-t border-border space-y-2.5 pt-4">
          {section.topics.map(topic => (
            <TopicCard key={topic.title} topic={topic} />
          ))}
        </div>
      )}
    </div>
  )
}

// ─── Page ─────────────────────────────────────────────────────────────────────

export function HelpPage() {
  const [searchQuery, setSearchQuery] = useState('')

  const quickLinks = [
    { label: 'Tables', id: 'tables', icon: Table },
    { label: 'DB Designer', id: 'designer', icon: Database },
    { label: 'Forms', id: 'forms', icon: FileText },
    { label: 'DataGrids', id: 'data-grids', icon: Table },
    { label: 'Rules', id: 'rules', icon: ScrollText },
    { label: 'Workflows', id: 'workflows', icon: Workflow },
    { label: 'AI Builder', id: 'ai-builder', icon: Zap },
    { label: 'AI Chat', id: 'ai-chat', icon: MessageSquare },
    { label: 'Knowledge Bases', id: 'knowledge-bases', icon: BookOpenCheck },
    { label: 'Members & Roles', id: 'members', icon: Users },
    { label: 'Publishing', id: 'publishing', icon: GitBranch },
    { label: 'Import / Export', id: 'export-import', icon: Download },
  ]

  return (
    <div className="flex-1 overflow-auto">
      <div className="max-w-3xl mx-auto px-6 py-8">

        {/* Header */}
        <div className="mb-8">
          <h1 className="text-2xl font-bold text-foreground">User Guide</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Complete documentation for every feature in Pike. Click any section to expand it.
          </p>
        </div>

        {/* Search */}
        <div className="relative mb-6">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground pointer-events-none" />
          <Input
            placeholder="Search documentation…"
            value={searchQuery}
            onChange={e => setSearchQuery(e.target.value)}
            className="pl-9"
          />
          {searchQuery && (
            <button
              onClick={() => setSearchQuery('')}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground text-xs"
            >
              Clear
            </button>
          )}
        </div>

        {!searchQuery && (
          <>
            {/* Getting Started */}
            <div className="mb-6 rounded-xl border border-primary/20 bg-primary/5 p-5">
              <h2 className="text-sm font-semibold text-primary mb-3">Getting Started</h2>
              <ol className="space-y-2 text-sm text-muted-foreground list-decimal list-inside">
                <li>Open the <strong className="text-foreground">App Builder</strong> panel (Ctrl+I, on every screen of an app) to scaffold tables, forms, pages and workflows from a plain-English description.</li>
                <li>Open the <strong className="text-foreground">DB Designer</strong> to review the schema and draw relationships between tables visually.</li>
                <li>Go to <strong className="text-foreground">Tables</strong> to refine fields, then use <strong className="text-foreground">Data Grids</strong> to enter records and import data from Excel or CSV.</li>
                <li>Build a <strong className="text-foreground">Form</strong> so non-admin users can enter records without accessing the raw grid.</li>
                <li>Create <strong className="text-foreground">Reports</strong> and assemble them into a <strong className="text-foreground">Page</strong> (dashboard) for at-a-glance insights.</li>
                <li>Set up <strong className="text-foreground">Workflows</strong> to automate emails, record updates, and notifications.</li>
                <li>Invite <strong className="text-foreground">Members</strong> with appropriate roles and <strong className="text-foreground">Publish</strong> the app to make it live.</li>
              </ol>
            </div>

            {/* Quick links */}
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 mb-8">
              {quickLinks.map(ql => {
                const Icon = ql.icon
                return (
                  <button
                    key={ql.id}
                    onClick={() => {
                      const el = document.getElementById(ql.id)
                      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
                    }}
                    className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2.5 text-sm text-muted-foreground hover:text-foreground hover:border-primary/40 hover:bg-muted/20 transition-colors text-left"
                  >
                    <Icon className="h-4 w-4 shrink-0 text-primary/70" />
                    {ql.label}
                  </button>
                )
              })}
            </div>
          </>
        )}

        {/* Sections */}
        <div className="space-y-3">
          {sections.map(section => (
            <SectionCard key={section.id} section={section} searchQuery={searchQuery} />
          ))}
        </div>

        <div className="mt-10 text-center text-xs text-muted-foreground/40">
          Pike — Low-code application platform · {sections.reduce((n, s) => n + s.topics.length, 0)} topics across {sections.length} sections
        </div>
      </div>
    </div>
  )
}

# Copyright (c) 2023, VV SYSTEMS DEVELOPER LTD and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
from operator import mul
import frappe
import time
import datetime
from frappe.model.document import Document
from frappe.model.mapper import get_mapped_doc
import json
from frappe.utils import nowdate, cstr, cint, flt, comma_or, now, add_days
from frappe import _, msgprint
from vsd_fleet_ms.utils.dimension import set_dimension
from vsd_fleet_ms.utils.document_links import sync_cargo_registration_links
from vsd_fleet_ms.vsd_fleet_ms.doctype.requested_payment.requested_payment import request_funds

import aoerp_tools
from aoerp_tools.util.angola import get_taxa_iva

class CargoRegistration(Document):
	def before_save(self):
		print ('Cargo registration... BEFORE SAVE')
		sync_cargo_registration_links(self)
		if self.get('requested_fund'):
			for row in self.get('requested_fund'):
				if row.request_status == "Requested":
					funds_args = {
						"reference_doctype": 'Cargo Registration',
						"reference_docname": self.name,
						"company": self.company
					}
					request_funds(**funds_args)
					break 
	def before_cancel(self):
		print ('Before cancel....')
		if self.trip:
			if frappe.get_value('Trips',self.trip,'trip_status') != 'Completed' and frappe.get_value('Trips',self.trip,'trip_completed') != 1:
				print ('Can cancel Fuel and the Trip itself....')
				stock_entry = frappe.get_value('Trips',self.trip,'stock_out_entry')
				if stock_entry:
					stockout_entry = frappe.get_doc('Stock Entry', stock_entry)
					if stockout_entry.docstatus == 1:
						stockout_entry.cancel()
						frappe.db.commit()

					elif stockout_entry.docstatus == 0:
						#In Draft, just DELETE
						stock_entry.delete()
						frappe.db.commit()


					#Now Cancel the TRIP
					frappe.db.sql(""" UPDATE `tabTrips` set status='Cancelled', docstatus=2, trip_status='Cancelled' where name=%s """,self.trip,as_dict=False)
					frappe.db.commit()

			else:
				frappe.validated = False
				frappe.throw('Já não pode cancelar pois a Viagem já terminou.')

	def on_cancel(self):
		#After cancel.... try to cancel the Manisfest.
		if self.docstatus == 2:
			#Manifest cancel
			manifest_entry = frappe.get_doc('Manifest', self.manifest)
			manifest_entry.cancel()
			frappe.db.commit()


@frappe.whitelist()
def create_sales_invoice(doc, rows):
	doc = frappe.get_doc(json.loads(doc))
	rows = json.loads(rows)
	if not rows:
		return
	items = []
	item_row_per = []
	for row in rows:
		description = ""
		trip_info = None
		if row.get("transporter_type"):
			if row["transporter_type"] == "In House":
				description += "<b>VEHICLE NUMBER: " + row["assigned_truck"]
				if row["created_trip"]:
					trip_info = "<BR>TRIP: " + row["created_trip"]
			elif row["transporter_type"] == "Sub-Contractor":
				description += "<b>VEHICLE NUMBER: " + row["truck_number"]
				description += "<br><b>DRIVER NAME: " + row["driver_name"]
		if row["cargo_route"]:
			description += "<BR>ROUTE: " + row["cargo_route"]
		if trip_info:
			description += trip_info

		#FIX 19-03-2026; Removed for now as field not EXIST
		'''
		if row["allow_bill_on_weight"] == 1:
			item = frappe._dict({
					"item_code": row["service_item"],
					"qty": row.get("net_weight_tonne"),
					"uom": row["bill_uom"],
					"rate": row["rate"],
					"description": description,
					"cargo_id": row.get("name"),
				}
			)
			item_row_per.append([row, item])
			items.append(item)
		else:
			item = frappe._dict({
				"item_code": row["service_item"],
				"qty": 1,
				"uom": row["bill_uom"],
				"rate": row["rate"],
				"description": description,
				"cargo_id": row.get("name"),
				}
			)
			item_row_per.append([row, item])
			items.append(item)
		'''

		item = frappe._dict({
			"item_code": row["service_item"],
			"qty": 1,
			#"uom": row["bill_uom"], REMOVED 19-03-2026
			"rate": row["rate"],
			"description": description,
			"cargo_id": row.get("name"),
			}
		)
		item_row_per.append([row, item])
		items.append(item)
		
	iva_default = aoerp_tools.util.angola.get_taxa_iva()
	invoice = frappe.get_doc(
		dict(
			doctype="Sales Invoice",
			customer=doc.customer,
			currency=row["currency"],
			posting_date=nowdate(),
			company=doc.company,
			items=items,
			taxes_and_charges=iva_default[0].parent
		),
	)

	set_dimension(doc, invoice, src_child=row)
	invoice.items = []
	for i in item_row_per:
		set_dimension(doc, invoice, src_child=i[0], tr_child=i[1])
		invoice.append("items", i[1])
	
	frappe.flags.ignore_account_permission = True
	invoice.set_taxes()
	invoice.set_missing_values()
	invoice.flags.ignore_mandatory = True
	invoice.calculate_taxes_and_totals()
	invoice.insert(ignore_permissions=True)
	#FIX 16-07-2026
	invoice.submit_on_creation = False
	invoice.status = "Draft"

	for item in doc.cargo_details:
		if item.name in [i["name"] for i in rows]:
			item.invoice = invoice.name
			# if item.transporter_type == "In House":
			#     trip = frappe.get_doc("Trips", item.created_trip)
			#     trip.invoice_number = invoice.name
			#     trip.save()
	#FIX 16-07-2026
	if doc.docstatus == 0:
		doc.save()
	else:
		frappe.db.sql(""" UPDATE `tabCargo Detail` set invoice = %s where parent = %s and isnull(invoice) """, (invoice.name,doc.name), as_dict=False)
		frappe.db.commit()
		   
		
	frappe.msgprint(_("Sales Invoice {0} Created").format(invoice.name), alert=True)
	return invoice


@frappe.whitelist()
def create_quotation(doc, rows):
	doc = frappe.get_doc(json.loads(doc))
	rows = json.loads(rows)
	print ('Create quotation...')
	print (rows)
	if not rows:
		return
	items = []
	item_row_per = []
	for row in rows:
		description = ""
		trip_info = None


		if row["cargo_route"]:
			#FIX 05-08-2026
			if description:
				description += "<BR>" + _("ROUTE") + ": " + row["cargo_route"]
			else:
				description += _("ROUTE") + ": " + row["cargo_route"]

		if row.get("transporter_type"):
			if row["transporter_type"] == "In House":
				
				if row["created_trip"]:
					trip_info = "<BR>" + _("TRIP") + ": " + row["created_trip"] + "&nbsp;&nbsp;" + "<b>" + _("VEHICLE NUMBER") + ": " + row["assigned_truck"]
					description += "<br><b>" + _("DRIVER NAME") + ": " + row["driver_name"]
				else:
					description += "<b>" + _("VEHICLE NUMBER") + ": " + row["assigned_truck"]

			elif row["transporter_type"] == "Sub-Contractor":
				description += "<b>" + _("VEHICLE NUMBER") + ": " + row["truck_number"]
				description += "<br><b>" + _("DRIVER NAME") + ": " + row["driver_name"]

		if row.get("manifest_number"):
			manifesto = frappe.get_doc("Manifest", row.get("manifest_number"))
			print (manifesto.transporter_type)
			if manifesto.transporter_type == "In House":
				
				if manifesto.vehicle_trip:
					trip_info = "<BR>" + _("TRIP") + ": " + manifesto.vehicle_trip + "&nbsp;&nbsp;&nbsp;&nbsp;" + "<b>" + _("VEHICLE NUMBER") + ": " + manifesto.truck_license_plate_no
					description += "<br><b>" + _("DRIVER NAME") + ": " + manifesto.driver_name
				else:
					description += "<b>" + _("VEHICLE NUMBER") + ": " + manifesto.truck_license_plate_no

			elif manifesto.transporter_type == "Sub-Contractor":
				description += "<b>" + _("VEHICLE NUMBER") + ": " + manifesto.truck_license_plate_no
				description += "<br><b>" + _("DRIVER NAME") + ": " + manifesto.driver_name


		if trip_info:
			description += trip_info

			#FIX 07-08-2026; Add Extra Details from Cargo Registration
			#tmpcargo_regis = frappe.db.sql(""" SELECT name,manifest from `tabCargo Registration` where docstatus =1 and manifest=%s """,manifesto.name,as_dict=True)
			cargo_regis = frappe.get_doc("Cargo Registration",row.get("parent"))
			if cargo_regis.cargo_details[0].extra_details:
				print ('cargo extra details')
				print (cargo_regis.cargo_details[0].extra_details )
				#description += "<br>" + cargo_regis.cargo_details[0].extra_details.split('\n')
				description += "<br>" + "<br>".join(cargo_regis.cargo_details[0].extra_details.split('\n'))


		#FIX 19-03-2026; Removed for now as field not EXIST
		'''
		if row["allow_bill_on_weight"] == 1:
			item = frappe._dict({
					"item_code": row["service_item"],
					"qty": row.get("net_weight_tonne"),
					"uom": row["bill_uom"],
					"rate": row["rate"],
					"description": description,
					"cargo_id": row.get("name"),
				}
			)
			item_row_per.append([row, item])
			items.append(item)
		else:
			item = frappe._dict({
				"item_code": row["service_item"],
				"qty": 1,
				"uom": row["bill_uom"],
				"rate": row["rate"],
				"description": description,
				"cargo_id": row.get("name"),
				}
			)
			item_row_per.append([row, item])
			items.append(item)
		'''

		item = frappe._dict({
			"item_code": row["service_item"],
			"qty": 1,
			#"uom": row["bill_uom"], REMOVED 19-03-2026
			"rate": row["rate"],
			"description": description,
			"cargo_id": row.get("name"),
			}
		)
		item_row_per.append([row, item])
		items.append(item)
		
	iva_default = aoerp_tools.util.angola.get_taxa_iva()
	invoice = frappe.get_doc(
		dict(
			doctype="Quotation",
			party_name=doc.customer,
			currency=row["currency"],
			transaction_date=nowdate(),
			valid_till=frappe.utils.add_days(frappe.utils.today(),30),
			company=doc.company,
			items=items,
			taxes_and_charges=iva_default[0].parent
		),
	)

	set_dimension(doc, invoice, src_child=row)
	invoice.items = []
	for i in item_row_per:
		set_dimension(doc, invoice, src_child=i[0], tr_child=i[1])
		invoice.append("items", i[1])
	
	frappe.flags.ignore_account_permission = True
	invoice.set_taxes()
	invoice.set_missing_values()
	invoice.flags.ignore_mandatory = True
	invoice.calculate_taxes_and_totals()
	invoice.insert(ignore_permissions=True)
	#FIX 16-07-2026
	invoice.submit_on_creation = False
	invoice.status = "Draft"

	for item in doc.cargo_details:
		if item.name in [i["name"] for i in rows]:
			item.quotation = invoice.name
			# if item.transporter_type == "In House":
			#     trip = frappe.get_doc("Trips", item.created_trip)
			#     trip.invoice_number = invoice.name
			#     trip.save()
	#FIX 16-07-2026
	if doc.docstatus == 0:
		doc.save()
	else:
		frappe.db.sql(""" UPDATE `tabCargo Detail` set quotation = %s where parent = %s and isnull(quotation) """, (invoice.name,doc.name), as_dict=False)
		frappe.db.commit()
		   
		
	frappe.msgprint(_("Quotation {0} Created").format(invoice.name), alert=True)
	return invoice
import urllib

import system.net
import system.tag
import system.util


class MovuEquipmentClient:
	def __init__(self, base_url="http://localhost", tag_provider='default', tag_root='Movu/Equipment'):
		self.url = base_url.rstrip("/")
		self.tag_provider = tag_provider or "default"
		self.tag_root = tag_root.strip("/ ")
		self.client = system.net.httpClient(timeout=10000)
		self.headers = {"Content-Type": "application/json", "Accept": "application/json"}

	def _url(self, path):
		return self.url.rstrip("/") + "/" + path.lstrip("/")

	def _default_tag_path(self, tag_name):
		parts = [self.tag_provider]
		if self.tag_root:
			parts.extend(self.tag_root.split("/"))
		parts.append(tag_name)
		return "[" + parts[0] + "]" + "/".join(parts[1:])

	def _parent_path(self, tag_path):
		return tag_path.rsplit("/", 1)[0]

	def _member_name(self, tag_path):
		return tag_path.rstrip("/").rsplit("/", 1)[-1]

	def _ensure_instance(self, tag_path, udt_type):
		tag = {
			"name": self._member_name(tag_path),
			"tagType": "UdtInstance",
			"typeId": udt_type
		}
		system.tag.configure(self._parent_path(tag_path), [tag], "m")

	def _decode_response(self, response):
		text = getattr(response, "text", "")
		if text is None:
			return None
		text = str(text).strip()
		if not text:
			return None
		try:
			return system.util.jsonDecode(text)
		except Exception:
			return None

	def _is_success(self, response):
		try:
			status = response.getStatusCode()
			return 200 <= status < 300
		except Exception:
			return False

	def _populate_object(self, base_path, value):
		if isinstance(value, dict):
			for key in value:
				child_path = base_path + "/" + str(key)
				child_value = value[key]
				if isinstance(child_value, dict):
					self._populate_object(child_path, child_value)
				elif isinstance(child_value, list):
					system.tag.write(child_path, system.util.jsonEncode(child_value))
				else:
					system.tag.write(child_path, child_value)

	def _populate_response(self, response, udt_type, tag_name, tag_path=None, item_udt_type=None):
		if not self._is_success(response):
			return False
		payload = self._decode_response(response)
		if payload is None:
			return False
		instance_path = tag_path or self._default_tag_path(tag_name)
		if isinstance(payload, list):
			if item_udt_type:
				folder = {
					"name": self._member_name(instance_path),
					"tagType": "Folder",
					"tags": []
				}
				system.tag.configure(self._parent_path(instance_path), [folder], "m")
				for index in range(len(payload)):
					item_path = instance_path + "/" + str(index)
					self._ensure_instance(item_path, item_udt_type)
					self._populate_object(item_path, payload[index])
			else:
				tag = {
					"name": self._member_name(instance_path),
					"tagType": "AtomicTag",
					"valueSource": "memory",
					"dataType": "String",
					"value": ""
				}
				system.tag.configure(self._parent_path(instance_path), [tag], "m")
				system.tag.write(instance_path, system.util.jsonEncode(payload))
			return True
		if isinstance(payload, dict):
			if udt_type:
				self._ensure_instance(instance_path, udt_type)
			self._populate_object(instance_path, payload)
			return True
		tag = {
			"name": self._member_name(instance_path),
			"tagType": "AtomicTag",
			"valueSource": "memory",
			"dataType": "String",
			"value": ""
		}
		system.tag.configure(self._parent_path(instance_path), [tag], "m")
		system.tag.write(instance_path, system.util.jsonEncode(payload))
		return True

	def _request(self, method, path, body=None, udt_type=None, tag_name=None, tag_path=None, item_udt_type=None, query=None):
		full_path = self._url(path)
		if query:
			full_path = full_path + "?" + urllib.urlencode(query)
		method = method.upper()
		if method == "GET":
			response = self.client.get(full_path, headers=self.headers)
		elif method == "POST":
			response = self.client.post(full_path, data=system.util.jsonEncode(body), headers=self.headers)
		elif method == "PUT":
			response = self.client.put(full_path, data=system.util.jsonEncode(body), headers=self.headers)
		elif method == "DELETE":
			response = self.client.delete(full_path, headers=self.headers)
		else:
			response = self.client.request(method, full_path, data=system.util.jsonEncode(body), headers=self.headers)
		if udt_type or item_udt_type:
			self._populate_response(response, udt_type, tag_name, tag_path, item_udt_type)
		return response

	def equipment_health(self, tag_path=None):
		path = '/movu-api/equipment/v1/health'
		return self._request('GET', path, None, udt_type='OpenApi/MovuHealth', tag_name='equipment_health', tag_path=tag_path, query=None)

	def load_selection(self, body=None, tag_path=None):
		path = '/movu-api/equipment/v1/load/load-selection'
		return self._request('POST', path, body, udt_type='OpenApi/EligibleLoad', tag_name='load_selection', tag_path=tag_path, query=None)

	def store_entry_selection(self, body=None, tag_path=None):
		path = '/movu-api/equipment/v1/load/store/entry-selection'
		return self._request('POST', path, body, udt_type='OpenApi/EntryResult', tag_name='store_entry_selection', tag_path=tag_path, query=None)

	def transfer_entry_selection(self, body=None, tag_path=None):
		path = '/movu-api/equipment/v1/load/transfer/entry-selection'
		return self._request('POST', path, body, udt_type='OpenApi/EntryResult', tag_name='transfer_entry_selection', tag_path=tag_path, query=None)

	def upsert_load_by_extern_id(self, externId, body=None, tag_path=None):
		path = '/movu-api/equipment/v1/load/{externId}'
		path = path.replace('{externId}', str(externId))
		return self._request('PUT', path, body, udt_type='OpenApi/LoadIdentifier', tag_name='upsert_load_by_extern_id', tag_path=tag_path, query=None)

	def cancel_mission_external(self, externId, tag_path=None):
		path = '/movu-api/equipment/v1/mission/extern/{externId}/cancel'
		path = path.replace('{externId}', str(externId))
		return self._request('PUT', path, None, udt_type='OpenApi/CancellationDetails', tag_name='cancel_mission_external', tag_path=tag_path, query=None)

	def cancel_mission(self, missionId, tag_path=None):
		path = '/movu-api/equipment/v1/mission/{missionId}/cancel'
		path = path.replace('{missionId}', str(missionId))
		return self._request('PUT', path, None, udt_type='OpenApi/CancellationDetails', tag_name='cancel_mission', tag_path=tag_path, query=None)

	def retrieve_load(self, body=None, tag_path=None):
		path = '/movu-api/equipment/v1/mission/retrieve'
		return self._request('POST', path, body, udt_type='OpenApi/MissionIdentifier', tag_name='retrieve_load', tag_path=tag_path, query=None)

	def store_load(self, body=None, tag_path=None):
		path = '/movu-api/equipment/v1/mission/store'
		return self._request('POST', path, body, udt_type='OpenApi/MissionIdentifier', tag_name='store_load', tag_path=tag_path, query=None)

	def transfer_load(self, body=None, tag_path=None):
		path = '/movu-api/equipment/v1/mission/transfer'
		return self._request('POST', path, body, udt_type='OpenApi/MissionIdentifier', tag_name='transfer_load', tag_path=tag_path, query=None)

	def get_mission_external(self, externId, tag_path=None):
		path = '/movu-api/equipment/v1/mission/extern/{externId}'
		path = path.replace('{externId}', str(externId))
		return self._request('GET', path, None, udt_type='OpenApi/MissionDetails', tag_name='get_mission_external', tag_path=tag_path, query=None)

	def get_mission(self, missionId, tag_path=None):
		path = '/movu-api/equipment/v1/mission/{missionId}'
		path = path.replace('{missionId}', str(missionId))
		return self._request('GET', path, None, udt_type='OpenApi/MissionDetails', tag_name='get_mission', tag_path=tag_path, query=None)

	def update_mission_priority(self, missionId, tag_path=None):
		path = '/movu-api/equipment/v1/mission/{missionId}/priority'
		path = path.replace('{missionId}', str(missionId))
		return self._request('PUT', path, None, udt_type=None, tag_name='update_mission_priority', tag_path=tag_path, query=None)

	def cancel_task(self, taskId, tag_path=None):
		path = '/movu-api/equipment/v1/task/{taskId}/cancel'
		path = path.replace('{taskId}', str(taskId))
		return self._request('PUT', path, None, udt_type='OpenApi/CancellationDetails', tag_name='cancel_task', tag_path=tag_path, query=None)

	def get_task(self, taskId, tag_path=None):
		path = '/movu-api/equipment/v1/task/{taskId}'
		path = path.replace('{taskId}', str(taskId))
		return self._request('GET', path, None, udt_type='OpenApi/TaskDetails', tag_name='get_task', tag_path=tag_path, query=None)

	pass
